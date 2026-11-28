import io
import json
import sys

from .db import DB_PATH, reset_and_seed_db
from .tools import ShopToolExecutor

sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")


def main() -> None:
    if len(sys.argv) < 2:
        print(json.dumps({"error": "Usage: python -m shopshield.pi_tool_bridge <tool_name> (JSON via stdin or argv[2])"}))
        sys.exit(1)

    if not DB_PATH.exists():
        reset_and_seed_db()

    tool_name = sys.argv[1]
    raw_json = sys.argv[2] if len(sys.argv) >= 3 else sys.stdin.read()
    args = json.loads(raw_json or "{}")
    current_uid = args.pop("_session_user_id", None) or args.get("user_id") or "USR-VIP-01"
    executor = ShopToolExecutor(session_id="PI-EXT-SESSION", current_user_id=current_uid)
    fn = getattr(executor, tool_name, None)
    if not fn:
        print(json.dumps({"error": f"Unknown tool: {tool_name}"}))
        sys.exit(1)
    res = fn(**args)
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
