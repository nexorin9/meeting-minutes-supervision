"""``python -m minutes_supervision`` 入口。

六子命令（batch / confirm / writeback / ledger / doctor / bench）由 ``cli.main``
统一分发；退出码 0 成功 / 1 业务失败 / 2 参数或配置缺失 / 3 端点不可达。
"""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
