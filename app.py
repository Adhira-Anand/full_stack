import logging
import os
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path

from flask import Flask, abort, flash, redirect, render_template, request, url_for
from sqlalchemy.exc import SQLAlchemyError

from models import Booking, Resource, WaitlistEntry, db


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    database_path = Path(app.instance_path) / "booking.db"
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "local-booking-app-dev-key"),
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{database_path.as_posix()}",
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
    )
    if test_config:
        app.config.update(test_config)

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    db.init_app(app)

    with app.app_context():
        db.create_all()
        _seed_resources()

    @app.get("/")
    def index():
        search = request.args.get("q", "").strip()
        category = request.args.get("category", "").strip()
        query = Resource.query.filter_by(is_active=True)
        if search:
            like = f"%{search}%"
            query = query.filter(
                db.or_(
                    Resource.name.ilike(like),
                    Resource.category.ilike(like),
                    Resource.location.ilike(like),
                )
            )
        if category:
            query = query.filter_by(category=category)
        resources = query.order_by(Resource.category, Resource.name).all()
        categories = [
            row[0]
            for row in db.session.query(Resource.category)
            .filter_by(is_active=True)
            .distinct()
            .order_by(Resource.category)
            .all()
        ]
        return render_template(
            "index.html",
            resources=resources,
            categories=categories,
            search=search,
            selected_category=category,
        )

    @app.get("/resources/<int:resource_id>")
    def resource_detail(resource_id):
        resource = db.get_or_404(Resource, resource_id)
        raw_date = request.args.get("date", "")
        try:
            selected_date = date.fromisoformat(raw_date) if raw_date else date.today()
        except ValueError:
            flash("Choose a valid calendar date.", "error")
            selected_date = date.today()
        waitlist_start_value, waitlist_end_value = _waitlist_prefill(
            request.args.get("wait_start", ""),
            request.args.get("wait_end", ""),
            selected_date,
        )

        day_start = datetime.combine(selected_date, time.min)
        day_end = day_start + timedelta(days=1)
        bookings = (
            Booking.query.filter_by(resource_id=resource.id, status="CONFIRMED")
            .filter(Booking.start_time < day_end, Booking.end_time > day_start)
            .order_by(Booking.start_time)
            .all()
        )
        timeline = []
        free_slots = []
        cursor = day_start
        for booking in bookings:
            slot_start = max(booking.start_time, day_start)
            slot_end = min(booking.end_time, day_end)
            if cursor < slot_start:
                free_slots.append((cursor, slot_start))
            timeline.append((booking, slot_start, slot_end))
            cursor = max(cursor, slot_end)
        if cursor < day_end:
            free_slots.append((cursor, day_end))

        return render_template(
            "resource_detail.html",
            resource=resource,
            selected_date=selected_date,
            timeline=timeline,
            free_slots=free_slots,
            waitlist_start_value=waitlist_start_value,
            waitlist_end_value=waitlist_end_value,
        )

    @app.post("/resources/<int:resource_id>/book")
    def create_booking(resource_id):
        values = _booking_form_values(request.form, "booked_by")
        if values is None:
            return _resource_redirect(resource_id)
        booked_by, contact_email, start_time, end_time = values

        try:
            _begin_immediate()
            resource = db.session.get(Resource, resource_id)
            if resource is None:
                db.session.rollback()
                abort(404)
            if not resource.is_active:
                db.session.rollback()
                flash("This resource is currently unavailable.", "error")
                return _resource_redirect(resource_id, start_time.date())

            conflict = _find_conflict(resource_id, start_time, end_time)
            if conflict:
                db.session.rollback()
                flash(
                    "This resource is already booked from "
                    f"{conflict.start_time:%Y-%m-%d %H:%M} to "
                    f"{conflict.end_time:%Y-%m-%d %H:%M}. "
                    "No booking was created; you can join the waitlist below.",
                    "error",
                )
                return _resource_redirect(resource_id, start_time.date())

            db.session.add(
                Booking(
                    resource_id=resource_id,
                    booked_by=booked_by,
                    contact_email=contact_email,
                    start_time=start_time,
                    end_time=end_time,
                )
            )
            db.session.commit()
            flash("Your booking is confirmed.", "success")
            return redirect(url_for("bookings"))
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Could not create booking")
            flash("The booking could not be saved. Please try again.", "error")
            return _resource_redirect(resource_id, start_time.date())

    @app.post("/resources/<int:resource_id>/waitlist")
    def create_waitlist_entry(resource_id):
        values = _booking_form_values(request.form, "requested_by")
        if values is None:
            return _resource_redirect(resource_id)
        requested_by, contact_email, start_time, end_time = values

        try:
            _begin_immediate()
            resource = db.session.get(Resource, resource_id)
            if resource is None:
                db.session.rollback()
                abort(404)
            if not resource.is_active:
                db.session.rollback()
                flash("This resource is currently unavailable.", "error")
                return _resource_redirect(resource_id, start_time.date())
            if _find_conflict(resource_id, start_time, end_time) is None:
                db.session.rollback()
                flash(
                    "That interval is currently available; book it instead of joining the waitlist.",
                    "error",
                )
                return _resource_redirect(resource_id, start_time.date())

            db.session.add(
                WaitlistEntry(
                    resource_id=resource_id,
                    requested_by=requested_by,
                    contact_email=contact_email,
                    start_time=start_time,
                    end_time=end_time,
                )
            )
            db.session.commit()
            flash("You have been added to the waitlist.", "success")
            return redirect(url_for("bookings", name=requested_by))
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Could not add waitlist entry")
            flash("The waitlist entry could not be saved. Please try again.", "error")
            return _resource_redirect(resource_id, start_time.date())

    @app.get("/bookings")
    def bookings():
        name = request.args.get("name", "").strip()
        booking_query = Booking.query.join(Resource)
        waitlist_query = WaitlistEntry.query.join(Resource)
        if name:
            pattern = f"%{name}%"
            booking_query = booking_query.filter(Booking.booked_by.ilike(pattern))
            waitlist_query = waitlist_query.filter(
                WaitlistEntry.requested_by.ilike(pattern)
            )
        all_bookings = booking_query.order_by(Booking.start_time.desc()).all()
        all_waitlist_entries = waitlist_query.order_by(
            WaitlistEntry.created_at.desc()
        ).all()
        return render_template(
            "bookings.html",
            bookings=all_bookings,
            waitlist_entries=all_waitlist_entries,
            name=name,
        )

    @app.post("/bookings/<int:booking_id>/cancel")
    def cancel_booking(booking_id):
        try:
            _begin_immediate()
            booking = db.session.get(Booking, booking_id)
            if booking is None:
                db.session.rollback()
                abort(404)
            if booking.status != "CONFIRMED":
                db.session.rollback()
                flash("Only confirmed bookings can be cancelled.", "error")
                return redirect(url_for("bookings"))

            booking.status = "CANCELLED"
            candidates = (
                WaitlistEntry.query.filter_by(
                    resource_id=booking.resource_id, status="WAITING"
                )
                .filter(
                    WaitlistEntry.start_time < booking.end_time,
                    WaitlistEntry.end_time > booking.start_time,
                )
                .order_by(WaitlistEntry.created_at, WaitlistEntry.id)
                .all()
            )
            promoted = None
            for entry in candidates:
                if _find_conflict(
                    entry.resource_id, entry.start_time, entry.end_time
                ) is None:
                    entry.status = "PROMOTED"
                    db.session.add(
                        Booking(
                            resource_id=entry.resource_id,
                            booked_by=entry.requested_by,
                            contact_email=entry.contact_email,
                            start_time=entry.start_time,
                            end_time=entry.end_time,
                        )
                    )
                    promoted = entry
                    break

            db.session.commit()
            if promoted:
                flash(
                    f"Booking cancelled. {promoted.requested_by}'s waitlist request "
                    "was promoted to a confirmed booking.",
                    "success",
                )
            else:
                flash("Booking cancelled.", "success")
            return redirect(url_for("bookings"))
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Could not cancel booking or promote waitlist")
            flash(
                "The cancellation could not be completed. Please try again.",
                "error",
            )
            return redirect(url_for("bookings"))

    @app.post("/waitlist/<int:entry_id>/cancel")
    def cancel_waitlist_entry(entry_id):
        try:
            _begin_immediate()
            entry = db.session.get(WaitlistEntry, entry_id)
            if entry is None:
                db.session.rollback()
                abort(404)
            if entry.status != "WAITING":
                db.session.rollback()
                flash("Only waiting entries can be cancelled.", "error")
                return redirect(url_for("bookings"))
            entry.status = "CANCELLED"
            db.session.commit()
            flash("Waitlist entry cancelled.", "success")
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Could not cancel waitlist entry")
            flash("The waitlist entry could not be cancelled.", "error")
        return redirect(url_for("bookings"))

    @app.route("/manage", methods=["GET", "POST"])
    def manage():
        if request.method == "POST":
            resource, error = _resource_form_values(request.form)
            if error:
                flash(error, "error")
                return redirect(url_for("manage"))

            resource_id = request.form.get("resource_id", "").strip()
            if resource_id:
                try:
                    existing = db.session.get(Resource, int(resource_id))
                except ValueError:
                    existing = None
                if existing is None:
                    flash("The selected resource was not found.", "error")
                    return redirect(url_for("manage"))
                existing.name = resource["name"]
                existing.category = resource["category"]
                existing.location = resource["location"]
                existing.capacity = resource["capacity"]
                existing.is_active = resource["is_active"]
                message = "Resource updated."
            else:
                db.session.add(Resource(**resource))
                message = "Resource added."

            try:
                db.session.commit()
                flash(message, "success")
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception("Could not save resource")
                flash("The resource could not be saved. Please try again.", "error")
            return redirect(url_for("manage"))

        resources = Resource.query.order_by(Resource.category, Resource.name).all()
        edit_id = request.args.get("edit", type=int)
        editing_resource = db.session.get(Resource, edit_id) if edit_id else None
        if edit_id and editing_resource is None:
            flash("The selected resource was not found.", "error")
        return render_template(
            "manage.html", resources=resources, editing_resource=editing_resource
        )

    @app.post("/manage/resources/<int:resource_id>/toggle")
    def toggle_resource(resource_id):
        resource = db.session.get(Resource, resource_id)
        if resource is None:
            abort(404)
        resource.is_active = not resource.is_active
        try:
            db.session.commit()
            state = "activated" if resource.is_active else "deactivated"
            flash(f"Resource {state}.", "success")
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Could not change resource activation")
            flash("The resource status could not be changed.", "error")
        return redirect(url_for("manage"))

    return app


def _seed_resources():
    if Resource.query.count():
        return
    db.session.add_all(
        [
            Resource(
                name="Photon Imaging Microscope",
                category="Microscope",
                location="Science Building · Room 204",
                capacity=1,
            ),
            Resource(
                name="GPU Node A",
                category="GPU Node",
                location="Research Computing · Rack 3",
                capacity=1,
            ),
            Resource(
                name="Wet Lab 2",
                category="Lab Room",
                location="Life Sciences · Room 118",
                capacity=12,
            ),
            Resource(
                name="Innovation Seminar Hall",
                category="Seminar Hall",
                location="Engineering Building · Level 1",
                capacity=80,
            ),
        ]
    )
    db.session.commit()


def _begin_immediate():
    db.session.connection().exec_driver_sql("BEGIN IMMEDIATE")


def _find_conflict(resource_id, start_time, end_time):
    return (
        Booking.query.filter_by(resource_id=resource_id, status="CONFIRMED")
        .filter(
            Booking.start_time < end_time,
            Booking.end_time > start_time,
        )
        .order_by(Booking.start_time)
        .first()
    )


def _booking_form_values(form, name_field):
    name = form.get(name_field, "").strip()
    email = form.get("contact_email", "").strip() or None
    start_raw = form.get("start_time", "").strip()
    end_raw = form.get("end_time", "").strip()
    if not name:
        flash("Please enter a name.", "error")
        return None
    if len(name) > 120:
        flash("Names must be 120 characters or fewer.", "error")
        return None
    if email and (
        len(email) > 254
        or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
    ):
        flash("Enter a valid contact email address.", "error")
        return None
    try:
        start_time = datetime.fromisoformat(start_raw)
        end_time = datetime.fromisoformat(end_raw)
    except ValueError:
        flash("Enter a valid start and end date/time.", "error")
        return None
    if start_time.tzinfo is not None or end_time.tzinfo is not None:
        flash("Use local date and time values without a timezone offset.", "error")
        return None
    if end_time <= start_time:
        flash("The end time must be later than the start time.", "error")
        return None
    if start_time < datetime.now():
        flash("Bookings cannot start in the past.", "error")
        return None
    return name, email, start_time, end_time


def _waitlist_prefill(start_raw, end_raw, selected_date):
    default_start = datetime.combine(selected_date, time(9)).isoformat(timespec="minutes")
    default_end = datetime.combine(selected_date, time(10)).isoformat(timespec="minutes")
    try:
        start_time = datetime.fromisoformat(start_raw)
        end_time = datetime.fromisoformat(end_raw)
    except ValueError:
        return default_start, default_end
    if (
        start_time.tzinfo is not None
        or end_time.tzinfo is not None
        or end_time <= start_time
    ):
        return default_start, default_end
    return (
        start_time.isoformat(timespec="minutes"),
        end_time.isoformat(timespec="minutes"),
    )


def _resource_form_values(form):
    name = form.get("name", "").strip()
    category = form.get("category", "").strip()
    location = form.get("location", "").strip()
    capacity_raw = form.get("capacity", "").strip()
    if not name or not category or not location:
        return None, "Name, category, and location are required."
    if len(name) > 120 or len(category) > 80 or len(location) > 120:
        return None, "One or more resource fields exceed their maximum length."
    try:
        capacity = int(capacity_raw)
    except ValueError:
        return None, "Capacity must be a positive whole number."
    if capacity < 1:
        return None, "Capacity must be a positive whole number."
    return {
        "name": name,
        "category": category,
        "location": location,
        "capacity": capacity,
        "is_active": "is_active" in form,
    }, None


def _resource_redirect(resource_id, selected_date=None):
    kwargs = {"resource_id": resource_id}
    if selected_date:
        kwargs["date"] = selected_date.isoformat()
    return redirect(url_for("resource_detail", **kwargs))


app = create_app()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run(
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG") == "1",
    )
