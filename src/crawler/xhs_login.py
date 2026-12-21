# -*- coding: utf-8 -*-
"""小红书扫码登录脚本（FR-012）——由网站后台用工具 venv 的 python 启动。

数据源/可行性依据：docs/可行性调查.md（纯 HTTP 扫码流程已验证可用）。
运行环境：必须使用 xiaohongshu-cli 所在的 venv（依赖 xhs_cli 与 qrcode），
路径来自 config 的 sources.xiaohongshu.tool_python。

产物（均在仓库 data/ 目录，已 gitignore）：
- xhs_qr.png            登录二维码图片（网页展示）
- xhs_login_state.json  登录状态文件：waiting / scanned / confirmed / ok / failed
"""
from __future__ import annotations

import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
QR_PNG = DATA / "xhs_qr.png"
STATE = DATA / "xhs_login_state.json"


def write_state(state: str, message: str = "") -> None:
    """把当前登录状态写给网页（覆盖写入，带时间戳）。"""
    DATA.mkdir(parents=True, exist_ok=True)
    STATE.write_text(
        json.dumps({
            "state": state,
            "message": message,
            "updated_at": time.time(),
        }, ensure_ascii=False),
        encoding="utf-8",
    )


def save_qr(data: str) -> bool:
    """把二维码内容渲染成 PNG（替代终端渲染，供网页 <img> 展示）。"""
    import qrcode

    DATA.mkdir(parents=True, exist_ok=True)
    img = qrcode.make(data)
    img.save(QR_PNG)
    write_state("waiting", "二维码已生成，请用小红书 App 扫码（约 4 分钟内有效）")
    return True


def main() -> None:
    import xhs_cli.qr_login as ql

    write_state("waiting", "正在创建二维码…")
    ql._display_qr_in_terminal = save_qr

    def on_status(msg: str) -> None:
        text = (msg or "").strip()
        if "Scanned" in text:
            write_state("scanned", "已扫码，请在手机上确认登录")
        elif "confirmed" in text.lower():
            write_state("confirmed", "已确认，正在保存登录态…")
        else:
            write_state("waiting", text or "等待扫码…")

    try:
        ql.qrcode_login(prefer_browser_assisted=False, timeout_s=240, on_status=on_status)
    except Exception as e:  # noqa: BLE001 —— 登录脚本要把失败原因写给网页看
        write_state("failed", f"登录失败：{type(e).__name__}: {e}")
        raise SystemExit(1)
    write_state("ok", "登录成功，登录态已保存")


if __name__ == "__main__":
    main()
