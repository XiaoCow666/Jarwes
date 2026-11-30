"""Interactive WeChat Claw (iLink) QR-code login helper."""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
from pathlib import Path

import qrcode
from weixin_ilink_client import JsonCredentialStore, QrLoginManager, QrStatus

from jarwes.config import load_config


def _save_and_show_qr(qr_url: str, image_path: Path, open_window: bool) -> None:
    qr = qrcode.QRCode(border=2)
    qr.add_data(qr_url)
    qr.make(fit=True)

    img = qr.make_image(fill_color="black", back_color="white")
    image_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(image_path)

    print("\n" + "=" * 60)
    print("请使用手机微信扫描二维码，绑定 Antigravity 专属 Claw 通道：")
    print("=" * 60)
    try:
        qr.print_ascii(invert=True)
    except Exception:
        pass
    print(f"\n二维码图片已保存到: {image_path}")
    print(f"原始二维码链接: {qr_url}\n")

    if open_window and sys.platform == "win32":
        try:
            os.startfile(str(image_path))  # type: ignore[attr-defined]
        except OSError:
            pass
    elif open_window and sys.platform == "darwin":
        subprocess.Popen(["open", str(image_path)])


async def run_login(alias: str, force: bool, open_window: bool) -> int:
    cfg = load_config()
    store = JsonCredentialStore(cfg.credentials_path)

    existing = await store.get(alias)
    if existing is not None and not force:
        print(f"已检测到现有微信绑定凭证 (alias={alias}, account_id={existing.account_id})。")
        print("如需重新扫码或替换当前绑定，请加上 --force 参数运行。")
        return 0

    manager = QrLoginManager()
    try:
        local_tokens = () if force else await store.local_tokens()
        session = await manager.start(local_tokens=local_tokens)
        _save_and_show_qr(session.qrcode_url, cfg.qr_image_path, open_window)

        last_status: QrStatus | None = None
        while True:
            result = await manager.poll(session)
            if result.status != last_status:
                print(f"[扫码状态] {result.status.value}: {result.message}")
                last_status = result.status

            if result.status is QrStatus.CONFIRMED and result.credentials is not None:
                await store.save(alias, result.credentials)
                print("\n[成功] 微信 Claw (iLink) 登录成功！凭证已保存到:")
                print(f"  {cfg.credentials_path}")
                print(f"  bot account_id: {result.credentials.account_id}")
                print(f"  owner user_id : {result.credentials.user_id}")
                print(f"  api base_url  : {result.credentials.base_url}")
                return 0

            if result.status is QrStatus.ALREADY_BOUND:
                print("\n[提示] 该微信账号已绑定过 Claw 通道。")
                if existing is not None:
                    print("本地已有对应凭证，可直接启动桥接服务。")
                    return 0
                print("如果之前绑定的是 WorkBuddy 且未在微信端解绑，请先在手机微信 Claw 插件中解除旧绑定后重试。")
                return 2

            if result.status is QrStatus.EXPIRED:
                print("[提示] 二维码已过期，正在自动刷新...")
                session = await manager.refresh(session, local_tokens=local_tokens)
                _save_and_show_qr(session.qrcode_url, cfg.qr_image_path, open_window)
                last_status = None
                continue

            if result.status is QrStatus.NEED_VERIFY_CODE:
                code = await asyncio.to_thread(
                    input, "微信要求输入安全验证码（纯数字），请输入后按回车: "
                )
                manager.submit_verify_code(session, code)
                last_status = None
                continue

            if result.status is QrStatus.VERIFY_CODE_BLOCKED:
                print("[错误] 验证码尝试次数受限，请稍后再试。")
                return 3

            await asyncio.sleep(1.5)
    finally:
        await manager.aclose()


def main() -> int:
    parser = argparse.ArgumentParser(description="微信 Claw (iLink) 扫码登录工具")
    parser.add_argument("--alias", default=None, help="凭证别名，默认读取 WECHAT_ACCOUNT_ALIAS 或 default")
    parser.add_argument("--force", action="store_true", help="强制重新扫码并覆盖现有凭证")
    parser.add_argument("--no-open", action="store_true", help="不自动弹出二维码图片窗口")
    args = parser.parse_args()

    cfg = load_config()
    alias = args.alias or cfg.account_alias
    try:
        return asyncio.run(run_login(alias=alias, force=args.force, open_window=not args.no_open))
    except KeyboardInterrupt:
        print("\n已取消登录。")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
