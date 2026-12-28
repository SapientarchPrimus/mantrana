import argparse
import asyncio
import getpass
import sqlite3
import subprocess
import sys
from pathlib import Path

import claude_agent_sdk

from council import keys
from council.config import Settings, data_dir, load_settings, save_settings
from council.connectors.gemini import GeminiConnector
from council.ledger import Ledger
from council.runner import ask_one
from council.seats import SEATS, build, model_for
from council.types import ConnectorError, Reply

FREE_NOTICE = "Gemini is on a free key: Google may use what you send it, so keep private material out."


async def cmd_ask(args, settings: Settings) -> int:
    seats = list(dict.fromkeys(args.only or SEATS))
    if not args.question.strip():
        print("Write a question first.")
        return 1
    for seat in SEATS:
        if chosen := getattr(args, seat):
            setattr(settings, f"{seat}_model", chosen)
    connectors = build(settings, seats)
    ledger = Ledger(data_dir() / "usage.db")
    if "gemini" in seats and settings.gemini_tier == "free":
        print(FREE_NOTICE)
    print(f"Asking {', '.join(model_for(settings, s) for s in seats)}...\n", flush=True)

    async def run(seat: str) -> bool:
        model = model_for(settings, seat)
        outcome = await ask_one(connectors[seat], args.question, model, ledger, settings.timeout_seconds)
        if isinstance(outcome, Reply):
            print(f"=== {seat.upper()} | {outcome.model} | {outcome.seconds:.1f}s | "
                  f"{outcome.input_tokens} in, {outcome.output_tokens} out ===")
            print(outcome.text.strip())
            if outcome.warning:
                print(f"[{outcome.warning}]")
        else:
            print(f"=== {seat.upper()} | {model} | FAILED ===\n{outcome}")
        print(flush=True)
        return isinstance(outcome, Reply)

    results = await asyncio.gather(*(run(s) for s in seats))
    print(f"{sum(results)} of {len(seats)} models answered.")
    return 0 if all(results) else 1


async def cmd_models(args, settings: Settings) -> int:
    ok = True
    for seat, connector in build(settings, list(SEATS)).items():
        current = model_for(settings, seat)
        print(f"\n{seat.upper()} (using {current})")
        try:
            names = await asyncio.wait_for(connector.list_models(), 60)
        except (ConnectorError, TimeoutError) as exc:
            ok = False
            print(f"  FAILED: {exc or 'no response within 60 seconds'}")
            continue
        for name in names:
            print(f"  {'*' if name == current else ' '} {name}")
        if names and seat != "claude" and current not in names:
            ok = False
            print(f"  ! {current} isn't in this list. Pick another with: .\\mantrana use --{seat} NAME")
    return 0 if ok else 1


def read_clipboard() -> str:
    if sys.platform != "win32":
        return ""
    done = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
        capture_output=True, text=True, errors="replace", timeout=20,
    )
    return done.stdout


def cmd_key(args) -> int:
    name = args.provider.title()
    print(f"Copy your {name} API key, come back here and press Enter.")
    print("Mantrana reads it from the clipboard. You can also paste or type it, but nothing will show.")
    key = keys.clean_key(getpass.getpass("> ")) or keys.clean_key(read_clipboard())
    if problem := keys.problem_with(key):
        print(f"{problem} Nothing was saved. Copy the key again and rerun this command.")
        return 1
    print(f"Received {len(key)} characters, ending in {key[-4:]}.")
    if args.provider == "gemini":
        print("Checking it with Google...", flush=True)
        try:
            count = len(asyncio.run(asyncio.wait_for(GeminiConnector(key).list_models(), 30)))
            print(f"Google accepted it: {count} models available.")
        except (ConnectorError, TimeoutError) as exc:
            if isinstance(exc, ConnectorError) and exc.kind == "signin":
                print(f"Google rejected this key, so it was not saved.\nGoogle said: {exc.__cause__}")
                return 1
            print(f"Couldn't finish the check, so I'm saving it untested. {exc or 'Google took too long.'}")
    keys.set_key(args.provider, key)
    if keys.get_key(args.provider) != key:
        print("Windows didn't keep the key. Please send me this message.")
        return 1
    print("Saved in Windows Credential Manager." if sys.platform == "win32" else "Saved in your system keyring.")
    return 0


def cmd_signin() -> int:
    name = "claude.exe" if sys.platform == "win32" else "claude"
    program = Path(claude_agent_sdk.__file__).parent / "_bundled" / name
    if not program.exists():
        print("The Claude program is missing. Run setup.cmd again.")
        return 1
    return subprocess.call([str(program), "auth", "login", "--claudeai"])


def cmd_use(args, settings: Settings) -> int:
    for seat in SEATS:
        if chosen := getattr(args, seat):
            setattr(settings, f"{seat}_model", chosen)
    if args.gemini_tier:
        settings.gemini_tier = args.gemini_tier
    if args.claude_billing:
        settings.claude_billing = args.claude_billing
    save_settings(settings)
    for seat in SEATS:
        print(f"{seat:<7} {model_for(settings, seat)}")
    print(f"Gemini key type: {settings.gemini_tier}")
    print(f"Claude billing: {settings.claude_billing}")
    return 0


def cmd_usage() -> int:
    rows = Ledger(data_dir() / "usage.db").totals()
    if not rows:
        print("No calls recorded yet.")
        return 0
    print(f"{'Seat':<8}{'Model':<30}{'OK':>5}{'Failed':>8}{'In':>10}{'Out':>10}")
    for seat, model, good, bad, tokens_in, tokens_out in rows:
        print(f"{seat:<8}{model:<30}{good:>5}{bad:>8}{tokens_in:>10}{tokens_out:>10}")
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="mantrana")
    sub = root.add_subparsers(dest="command")
    sub.add_parser("app", help="open the Mantrana window (the default)")
    sub.add_parser("shortcut", help="add Mantrana to the desktop and Start menu")
    seat_flags = argparse.ArgumentParser(add_help=False)
    for seat in SEATS:
        seat_flags.add_argument(f"--{seat}", metavar="MODEL")
    ask = sub.add_parser("ask", parents=[seat_flags], help="send one question to every model")
    ask.add_argument("question")
    ask.add_argument("--only", nargs="+", choices=SEATS)
    sub.add_parser("models", help="list the models each account can use")
    sub.add_parser("signin", help="sign in with your Claude plan")
    key = sub.add_parser("key", help="save an API key")
    key.add_argument("provider", nargs="?", choices=("gemini", "claude"), default="gemini")
    use = sub.add_parser("use", parents=[seat_flags], help="change the default models")
    use.add_argument("--gemini-tier", choices=("free", "paid"))
    use.add_argument("--claude-billing", choices=("plan", "api"))
    sub.add_parser("usage", help="show recorded usage")
    return root


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parser().parse_args(argv)
    try:
        if args.command in (None, "app"):
            from council.window import open_window

            return open_window()
        settings = load_settings()
        if args.command == "shortcut":
            from council.window import make_shortcuts

            return make_shortcuts()
        if args.command == "ask":
            return asyncio.run(cmd_ask(args, settings))
        if args.command == "models":
            return asyncio.run(cmd_models(args, settings))
        if args.command == "signin":
            return cmd_signin()
        if args.command == "key":
            return cmd_key(args)
        if args.command == "use":
            return cmd_use(args, settings)
        return cmd_usage()
    except (ValueError, OSError, sqlite3.Error, ConnectorError) as exc:
        print(exc)
        return 1
    except KeyboardInterrupt:
        print("Stopped.")
        return 130
