"""
激活码验证算法（HMAC-SHA256）。
与 sidecar 共享相同的验证逻辑。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timezone

from app.core.settings import settings


def verify_activation_code(machine_id: str, activation_code: str) -> bool:
    """
    校验激活码是否有效。
    - 正式码格式为 "AIHC-XXXX-XXXX-XXXX-XXXX"，
      由 machine_id, edition, issued_date 通过 HMAC-SHA256 生成。
    """
    code = activation_code.strip().upper()
    if not code:
        return False

    if not code.startswith("AIHC-"):
        return False

    normalized = machine_id.strip().upper().replace(" ", "")
    secret = settings.license_hmac_secret
    today = datetime.now(timezone.utc).date()

    # 尝试最近 365 天内的日期，以及三种版本类型
    for day_offset in range(0, 366):
        issued = today.fromordinal(today.toordinal() - day_offset)
        for edition in ["pro", "trial", "dev"]:
            payload = f"{normalized}|{edition}|{issued.isoformat()}"
            digest = hmac.new(
                secret.encode("utf-8"),
                payload.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            candidate = f"AIHC-{digest[:4].upper()}-{digest[4:8].upper()}-{digest[8:12].upper()}-{digest[12:16].upper()}"
            if secrets.compare_digest(candidate, code):
                return True

    return False