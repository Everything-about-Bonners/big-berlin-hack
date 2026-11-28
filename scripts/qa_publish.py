#!/usr/bin/env python3
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone


def generate_markdown(results):
    output_path = "docs/QUALITY.md"
    total = len(results)
    passed = sum(1 for r in results if r.get("passed", r.get("pass", False)))
    failed = total - passed
    score = (passed / total * 100) if total > 0 else 0.0

    lines = [
        "# QA Quality Report",
        f"**Date**: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC",
        "",
        "## Summary",
        f"- **Total Tests**: {total}",
        f"- **Passed**: {passed}",
        f"- **Failed**: {failed}",
        f"- **Score**: {score:.2f}%",
        "",
        "## Detailed Findings",
        "| ID | Passed | Lane | Question | Feedback |",
        "|---|---|---|---|---|"
    ]

    for r in results:
        is_passed = bool(r.get("passed", r.get("pass", False)))
        pass_str = "✅" if is_passed else "❌"
        id_str = r.get("id", "N/A")
        lane = r.get("lane", "N/A")
        q = r.get("question", "N/A").replace("\n", " ")
        fb = r.get("feedback", r.get("reason", r.get("error", "N/A"))).replace("\n", " ")
        lines.append(f"| {id_str} | {pass_str} | {lane} | {q} | {fb} |")

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"Generated {output_path}")

def create_github_issues(results, dry_run=False):
    for r in results:
        is_passed = bool(r.get("passed", r.get("pass", False)))
        if not is_passed:
            title = f"QA Failure: {r.get('id', 'Unknown Test')}"
            lane_label = f"lane:{r.get('lane', 'core')}"
            
            body = (
                f"## QA Test Failed: {r.get('id', 'Unknown')}\n"
                f"**Question**: {r.get('question', 'N/A')}\n"
                f"**Feedback**: {r.get('feedback', r.get('reason', r.get('error', 'N/A')))}\n\n"
                "Please investigate and fix the agent's behavior."
            )

            cmd = [
                "gh", "issue", "create",
                "--title", title,
                "--body", body,
                "--label", "qa",
                "--label", "agent-ready",
                "--label", lane_label
            ]

            if dry_run:
                print(f"[DRY RUN] Would execute: {' '.join(cmd)}")
            else:
                print(f"Creating issue for failed test {r.get('id')}")
                try:
                    subprocess.run(cmd, check=True)
                except subprocess.CalledProcessError as e:
                    print(f"Failed to create issue for {r.get('id')}: {e}")

def main():
    parser = argparse.ArgumentParser(description="Publish QA results and open bugs.")
    parser.add_argument("--dry-run", action="store_true", help="Print issues instead of creating them.")
    parser.add_argument("--file", default="tests/qa/graded_answers.json", help="Path to the graded answers JSON file.")
    args = parser.parse_args()

    # Fallback to mock if requested file is tests/qa/graded_answers.json but it does not exist,
    # and tests/qa/mock_graded_answers.json exists.
    filepath = args.file
    if not os.path.exists(filepath):
        if filepath == "tests/qa/graded_answers.json" and os.path.exists("tests/qa/mock_graded_answers.json"):
            filepath = "tests/qa/mock_graded_answers.json"
            print(f"File {args.file} not found, using {filepath} instead.")
        else:
            print(f"Error: {filepath} not found.")
            sys.exit(1)

    with open(filepath, "r", encoding="utf-8") as f:
        try:
            results = json.load(f)
        except json.JSONDecodeError as e:
            print(f"Error parsing JSON from {filepath}: {e}")
            sys.exit(1)
            
    # Assuming list of dictionaries or a dict with a "results" key
    if isinstance(results, dict) and "results" in results:
        results_list = results["results"]
    elif isinstance(results, list):
        results_list = results
    else:
        print("Error: Unknown JSON format. Expected a list or a dict with 'results'.")
        sys.exit(1)

    generate_markdown(results_list)
    create_github_issues(results_list, dry_run=args.dry_run)

if __name__ == "__main__":
    main()
