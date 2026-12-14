import argparse
import os
import xml.etree.ElementTree as ET
from pathlib import Path


def _parse_junit(path: Path) -> tuple[int, int, int, float]:
    if not path.exists():
        return (0, 0, 0, 0.0)
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    total = failures = errors = skipped = 0
    elapsed = 0.0
    for suite in suites:
        total += int(suite.attrib.get("tests", 0))
        failures += int(suite.attrib.get("failures", 0))
        errors += int(suite.attrib.get("errors", 0))
        skipped += int(suite.attrib.get("skipped", 0))
        elapsed += float(suite.attrib.get("time", 0.0))
    passed = max(0, total - failures - errors - skipped)
    return (passed, failures + errors, skipped, elapsed)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="append", default=[], help="Label=path.xml")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    lines = [
        "### Dispatch Quality Pipeline Gate Summary",
        "",
        "| Layer / Suite | Passed | Failed | Skipped | Duration |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    any_fail = False
    for spec in args.report:
        label, raw_path = spec.split("=", 1)
        passed, failed, skipped, secs = _parse_junit(Path(raw_path))
        if failed > 0:
            any_fail = True
        lines.append(f"| {label} | {passed} | {failed} | {skipped} | {secs:.2f}s |")

    md = "\n".join(lines) + "\n"
    print(md)

    summary_file = os.getenv("GITHUB_STEP_SUMMARY")
    if summary_file:
        with Path(summary_file).open("a", encoding="utf-8") as fh:
            fh.write(md)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(md, encoding="utf-8")
    return 1 if any_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())