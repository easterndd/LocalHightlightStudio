# Decompiled with PyLingual (https://pylingual.io)
# Internal filename: 'app\\services\\license_service.py'
# Bytecode version: 3.14rc3 (3627)
# Source timestamp: 1970-01-01 00:00:00 UTC (0)

"""License activation and token validation (Phase 2 skeleton)."""
from __future__ import annotations
import hashlib
import secrets
from datetime import datetime, timezone

from app.core.database import execute, fetch_one
from app.core.license_crypto import verify_activation_code
from app.core.settings import settings
from shared.protocol.schemas import ActivateLicenseRequest, LicenseStatusResponse
def _generate_token(machine_id: str, activation_code: str) -> str:
    raw = f'{machine_id}:{activation_code}:{secrets.token_hex(8)}'
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()
async def get_license_status() -> LicenseStatusResponse:
    if settings.license_dev_skip:
        return LicenseStatusResponse(activated=True, dev_skip=True)
    else:
        row = await fetch_one('SELECT machine_id, token FROM license_store WHERE id = 1')
        if not row:
            return LicenseStatusResponse(activated=False, dev_skip=False)
        else:
            return LicenseStatusResponse(activated=True, machine_id=row['machine_id'], dev_skip=False)
async def activate_license(payload: ActivateLicenseRequest) -> tuple[bool, str]:
    code = payload.activation_code.strip()
    if not code:
        return (False, '')
    else:
        if not verify_activation_code(payload.machine_id, code):
            return (False, '')
        else:
            token = _generate_token(payload.machine_id, code)
            now = datetime.now(timezone.utc).isoformat()
            await execute('\n        INSERT INTO license_store (id, machine_id, activation_code, token, activated_at)\n        VALUES (1, ?, ?, ?, ?)\n        ON CONFLICT(id) DO UPDATE SET\n            machine_id = excluded.machine_id,\n            activation_code = excluded.activation_code,\n            token = excluded.token,\n            activated_at = excluded.activated_at\n        ', (payload.machine_id, code, token, now))
            return (True, token)
async def is_license_valid(token: str | None) -> bool:
    if settings.license_dev_skip:
        return True
    else:
        row = await fetch_one('SELECT token FROM license_store WHERE id = 1')
        if not row:
            return False
        else:
            if not token:
                return False
            else:
                return secrets.compare_digest(row['token'], token)
async def get_active_token() -> str | None:
    row = await fetch_one('SELECT token FROM license_store WHERE id = 1')
    if row:
        return row['token']
    else:
        return None