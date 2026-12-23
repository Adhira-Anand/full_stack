# Booking & Resource Conflict Engine

A small local web app for browsing shared resources, checking daily availability, booking time, and joining a waitlist. It uses Flask, SQLAlchemy, SQLite, and server-rendered Jinja templates—no Node.js or frontend build step is required.

There is no authentication. Anyone who can access the app can create and cancel bookings, edit resources, or deactivate them. Run it only on a trusted machine/network.

## Requirements

- Python 3.11 or newer
- pip

## Run on Windows (PowerShell)

Open the project folder in VS Code and run these commands in its integrated terminal:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

If PowerShell blocks virtual-environment activation, use `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` and `.\.venv\Scripts\python.exe app.py` instead.

## Run on macOS or Linux

From the project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

Open <http://127.0.0.1:5000>. The SQLite database is created at `instance/booking.db` on first startup, and a small set of sample resources is seeded automatically. The database is retained between runs.

## Using the app

- **Resources** (`/`): browse and filter active resources.
- **Resource detail** (`/resources/<id>`): inspect booked intervals and inferred free gaps for a date, create a booking, or request a waitlist entry for an interval that conflicts.
- **Bookings** (`/bookings`): search bookings and waitlist requests by name, cancel confirmed bookings, and cancel waiting entries.
- **Manage** (`/manage`): add, edit, activate, or deactivate resources.

Booking intervals use local machine time and are treated as half-open intervals: a booking ending at 11:00 does not conflict with another starting at 11:00. Only one confirmed booking may overlap a resource at a time; resource capacity is descriptive metadata. Cancelling a confirmed booking and promoting the earliest eligible overlapping waitlist request happen in one SQLite write transaction.

## Tests

```powershell
python -m unittest discover -s tests -v
```
