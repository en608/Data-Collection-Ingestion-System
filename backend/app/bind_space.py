"""Verify RAGFlow read access and explicitly bind the configured business space."""
import argparse
import asyncio
import json
import sys

import httpx

from .check_ragflow import check_ragflow
from .config import Settings, get_settings
from .providers.errors import ProviderError
from .providers.ragflow import RAGFlowProvider


def confirm_target(settings: Settings) -> bool:
    # Validate the URL first. A malformed address could contain credentials.
    provider = RAGFlowProvider(settings.ragflow_api_base, settings.ragflow_api_key, settings.ragflow_dataset_id)
    target = json.dumps({"space": settings.knowledge_space_id, "api": provider.base_url,
                         "dataset": settings.ragflow_dataset_id})
    print(target.replace(settings.ragflow_api_key, "[REDACTED]"), file=sys.stderr)
    print("请核对目标。验证读取权限后将绑定该空间或刷新同一绑定的验证时间。输入 yes 继续。", file=sys.stderr)
    return input().strip().lower() == "yes"


async def initialize_space(*, yes: bool = False, client: httpx.AsyncClient | None = None) -> dict:
    try:
        # Use exactly the same configuration throughout confirmation, probe and write.
        settings = get_settings().model_copy()
        if settings.app_mode != "live":
            return {"status": "error", "message": "仅正式服务可初始化空间绑定。"}
        if not yes and not settings.missing("knowledge") and not confirm_target(settings):
            return {"status": "cancelled", "message": "已取消绑定。"}
    except (EOFError, KeyboardInterrupt):
        return {"status": "cancelled", "message": "未收到确认，已取消绑定。"}
    except (ProviderError, ValueError):
        return {"status": "error", "message": "请检查配置格式、服务地址和 Dataset 标识。"}

    report = await check_ragflow(settings, client=client)
    if report["status"] != "ok":
        return report

    # A failed probe must not initialize the local schema or create a binding.
    # Keep all network I/O outside the write transaction.
    try:
        from .db import SessionLocal, init_db
        from .knowledge import BindingError, bind_verified_space

        init_db()
        try:
            with SessionLocal.begin() as db:
                space = bind_verified_space(db, settings)
                verified_at = space.verified_at.isoformat(timespec="milliseconds") + "Z"
        except BindingError as error:
            return {**report, "status": "error", "message": str(error)}
    except Exception:
        # Database errors may include DSNs, raw parameters, or credentials.
        return {**report, "status": "error", "message": "本地绑定未确认，请检查数据库连接、迁移及写入权限。"}
    return {**report, "binding": {"status": "bound", "verified_at": verified_at},
            "message": "已验证版本、Dataset 和文档列表读取权限，当前空间与目标绑定一致。"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--yes", action="store_true", help="确认使用后端配置中的空间和目标，无需交互。")
    args = parser.parse_args(argv)
    report = asyncio.run(initialize_space(yes=args.yes))
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
