# Voyage Management System (Flask + MySQL)

Roles: Super Admin, Company Admin, Customer, Ship Captain. Theme: blue and white.

## One-time setup (Windows, PowerShell, MySQL Workbench)

1. Install Python 3.10+ from python.org (tick "Add python.exe to PATH"). Install MySQL Server + MySQL Workbench if you don't have them.
2. Unzip `voyage_ms.zip`, e.g. to `C:\Users\<you>\Downloads\voyage_ms`.
3. Open MySQL Workbench -> click your Local instance (root) -> enter password.
4. Menu: File -> Open SQL Script -> choose `schema.sql`.
5. Click the lightning bolt icon (Execute). Left panel -> right-click empty area -> "Refresh All". You should see `voyage_db` with 9 tables.
6. Open the folder in VS Code (File -> Open Folder). Open a terminal (Terminal -> New Terminal).
7. Run:
   ```
   python -m venv venv
   venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   copy .env.example .env
   ```
   If activation is blocked: `Set-ExecutionPolicy -Scope Process Bypass`, then activate again.
8. Open `.env` and set `DB_PASSWORD` to your MySQL root password (same one you use in Workbench).
9. Run `python app.py`, then open http://127.0.0.1:5000

## Logins
- Super Admin: `superadmin` / `Admin@123` (change it after first login via Workbench)
- Others are created through the app.

## Test checklist (core flow)
1. Register a company (Register a shipping company). Try logging in: it should be blocked.
2. Super Admin -> Companies -> Approve. Note the Company ID (XXXA001).
3. Company Admin -> Ships -> add a ship (ID 001S01). Captains -> create a captain.
4. Assignments -> assign captain to the ship.
5. Register a customer, log in, New booking with that company.
6. Company Admin -> Bookings -> Approve. Voyages -> create voyage.
7. Mark cargo Awaiting Loading, Loading, Loaded.
8. Log in as captain (Company ID + username + password): Ready, Departed, location update, Arrived.
9. Company Admin -> Voyages -> Complete. Customer -> Track shipment shows the history.
10. Create a second company and confirm it cannot see the first company's data.

## Security notes
Every route checks the logged-in user, role and company_id on the backend, on every request. Passwords are hashed (Werkzeug). Sessions replace JWT (simpler for server-rendered Flask).

## Deploy: TiDB Cloud + Render
1. TiDB Cloud -> create a Starter cluster -> Connect -> note host, port (4000), user, password. Use database `test` or create `voyage_db`.
2. Push this repo to GitHub. Render -> New -> Blueprint -> pick the repo (reads `render.yaml`).
3. Fill the env vars Render asks for: `DB_HOST`, `DB_PORT=4000`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`, `SUPERADMIN_PASSWORD`, `UPI_ID` (optional). `DB_SSL` is already `true`.
4. Deploy. On every start `init_db.py` creates missing tables and the Super Admin (no manual SQL). Log in as `superadmin`.
Photos and logos are stored in the database, so they survive Render redeploys. Render free instances sleep when idle (first request is slow).
