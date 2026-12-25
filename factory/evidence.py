#!/usr/bin/env python3
import argparse
import subprocess
import sys


def run(command, tail):
    proc = subprocess.run(command, shell=True, capture_output=True, text=True, errors="replace")
    lines = [line.rstrip() for line in (proc.stdout + proc.stderr).splitlines() if line.strip()]
    shown = lines[-tail:] if tail else lines
    hidden = len(lines) - len(shown)
    block = [f"$ {command}"]
    if hidden:
        block.append(f"[{hidden} earlier lines not shown]")
    block += shown
    block.append(f"[exit {proc.returncode}]")
    return proc.returncode, "\n".join(block).replace("```", "'''")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Run commands and print a ready '## Evidence' section with their real output and exit status."
    )
    parser.add_argument("commands", nargs="+", help="each command as one quoted argument")
    parser.add_argument("--tail", type=int, default=15, help="lines of output to keep per command; 0 keeps all")
    args = parser.parse_args(argv)
    failed = False
    print("## Evidence\n")
    for command in args.commands:
        code, block = run(command, args.tail)
        failed = failed or code != 0
        print(f"```\n{block}\n```\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
