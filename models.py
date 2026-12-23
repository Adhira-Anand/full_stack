from datetime import datetime

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import CheckConstraint


db = SQLAlchemy()


class Resource(db.Model):
    __tablename__ = "resources"
    __table_args__ = (
        CheckConstraint("capacity > 0", name="ck_resources_capacity_positive"),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    category = db.Column(db.String(80), nullable=False)
    location = db.Column(db.String(120), nullable=False)
    capacity = db.Column(db.Integer, nullable=False, default=1)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    bookings = db.relationship("Booking", back_populates="resource")
    waitlist_entries = db.relationship("WaitlistEntry", back_populates="resource")


class Booking(db.Model):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint(
            "status IN ('CONFIRMED', 'CANCELLED')",
            name="ck_bookings_status",
        ),
        CheckConstraint("end_time > start_time", name="ck_bookings_time_order"),
    )

    id = db.Column(db.Integer, primary_key=True)
    resource_id = db.Column(
        db.Integer, db.ForeignKey("resources.id"), nullable=False, index=True
    )
    booked_by = db.Column(db.String(120), nullable=False)
    contact_email = db.Column(db.String(254))
    start_time = db.Column(db.DateTime, nullable=False, index=True)
    end_time = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="CONFIRMED", index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.now)

    resource = db.relationship("Resource", back_populates="bookings")


class WaitlistEntry(db.Model):
    __tablename__ = "waitlist_entries"
    __table_args__ = (
        CheckConstraint(
            "status IN ('WAITING', 'PROMOTED', 'CANCELLED')",
            name="ck_waitlist_status",
        ),
        CheckConstraint("end_time > start_time", name="ck_waitlist_time_order"),
    )

    id = db.Column(db.Integer, primary_key=True)
    resource_id = db.Column(
        db.Integer, db.ForeignKey("resources.id"), nullable=False, index=True
    )
    requested_by = db.Column(db.String(120), nullable=False)
    contact_email = db.Column(db.String(254))
    start_time = db.Column(db.DateTime, nullable=False, index=True)
    end_time = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="WAITING", index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.now)

    resource = db.relationship("Resource", back_populates="waitlist_entries")
