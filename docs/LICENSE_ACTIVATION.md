# Machine Code And Activation

LocalHighlightStudio uses a one-machine-one-code activation flow inherited from
the PyChramProject backend logic.

## Flow

```mermaid
flowchart TB
    Client["Client opens activation page"] --> Machine["GET /api/license/machine-id"]
    Machine --> Send["Customer sends machine ID to license owner"]
    Send --> Generate["License owner runs generate_license.py"]
    Generate --> Code["Activation code AIHC-XXXX-XXXX-XXXX-XXXX"]
    Code --> Activate["POST /api/license/activate"]
    Activate --> Store["license_store in SQLite"]
    Store --> Use["Write APIs are unlocked"]
```

## Machine ID

The backend generates a stable 16-character machine ID formatted as:

```text
XXXX-XXXX-XXXX-XXXX
```

Implementation:

- `backend/app/core/fingerprint.py`
- API: `GET /api/license/machine-id`
- Signals: host name, architecture, CPU string, OS name, OS release
- Hash: SHA-256, first 16 hex characters

## Activation Code

The activation code format is:

```text
AIHC-XXXX-XXXX-XXXX-XXXX
```

Generation algorithm:

```text
payload = "{MACHINE_ID}|{edition}|{issued_date}"
digest = HMAC-SHA256(secret, payload)
code = "AIHC-" + first 16 hex chars grouped by 4
```

Supported editions:

- `pro`
- `trial`
- `dev`

Client verification checks the last 365 UTC dates and the three known editions.
After a code matches, the backend stores a random local token in
`license_store`. The activation code is bound to the machine ID and cannot be
used on another machine.

## Generate A Code

Run this only on the license owner's machine:

```powershell
cd E:\myProject\LocalHighlightStudio\backend
python tools\generate_license.py 1A2B-3C4D-5E6F-7890 --edition pro
```

Example output:

```text
Machine ID : 1A2B-3C4D-5E6F-7890
Edition    : pro
Issued Date: 2026-06-30
Code       : AIHC-XXXX-XXXX-XXXX-XXXX
```

## Development Bypass

For local development only:

```powershell
$env:LICENSE_DEV_SKIP = "on"
```

Never enable the bypass in production packaging.

## Security Notes

- Do not distribute `backend/tools/generate_license.py` to customers.
- Do not publish `license_hmac_secret`.
- For production releases, rotate the default development secret before
  packaging.
- If the secret is leaked, rotate it and rebuild the app. Old activation codes
  generated with the leaked secret should be treated as compromised.

## Related Files

- `backend/app/core/fingerprint.py`
- `backend/app/core/license_crypto.py`
- `backend/app/services/license_service.py`
- `backend/app/api/routes/license.py`
- `backend/tools/generate_license.py`
- `shared/protocol/schemas.py`
