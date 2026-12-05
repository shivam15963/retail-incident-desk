import os
import re
import secrets
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime"


def main():
    password = secrets.token_urlsafe(18)
    timeout_test = os.environ.get("INCIDENT_SMOKE_EXPECT_TIMEOUT") == "1"
    output_name = "smoke-timeout" if timeout_test else "smoke"
    env = os.environ | {"INCIDENT_DATABASE": str(RUNTIME / f"smoke-{secrets.token_hex(5)}.sqlite3"),
                        "INCIDENT_DEMO_PASSWORD": password}
    if timeout_test:
        env["INCIDENT_GENERATION_TIMEOUT"] = "0.01"
    subprocess.run([sys.executable, "-m", "backend.bootstrap"], env=env, cwd=ROOT, check=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with (RUNTIME / f"{output_name}-server.log").open("w", encoding="utf-8") as log:
        server = subprocess.Popen([sys.executable, "-m", "backend.serve", "--port", str(port)], env=env, cwd=ROOT,
                                  stdout=log, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            for _ in range(60):
                try:
                    with urlopen(url + "/api/v1/health", timeout=1) as response:
                        if response.status == 200:
                            break
                except (URLError, TimeoutError):
                    time.sleep(0.5)
            else:
                raise RuntimeError("Smoke-test server did not start")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=os.environ.get("INCIDENT_BROWSER", "chrome"), headless=True)
                page = browser.new_page(viewport={"width": 1380, "height": 1040})
                page.clock.install()
                page.goto(url)
                page.get_by_label("Password").fill(password)
                page.get_by_role("button", name="Sign in", exact=True).click()
                expect(page.locator(".account").get_by_text("Analyst", exact=True)).to_be_visible()
                page.get_by_role("button", name="More filters", exact=True).click()
                assignee_filter = page.get_by_role("combobox", name="Assignee")
                expect(assignee_filter).to_contain_text("Specialist")
                expect(assignee_filter).to_contain_text("Administrator")
                page.get_by_role("button", name="New incident").click()
                page.get_by_label("Summary").fill("Checkout times out after the customer submits the cart")
                page.get_by_label("Description").fill("Customers cannot submit carts during a retail traffic ramp.")
                page.get_by_text("Logs and routing", exact=True).click()
                page.get_by_label("Log excerpt").fill(
                    "HTTP 504. Checkout pool wait rises while payment provider response times remain normal.")
                page.get_by_label("Impact").select_option("1")
                page.get_by_label("Urgency").select_option("1")
                page.get_by_role("button", name="Create incident", exact=True).click()
                page.get_by_role("button", name="Assign ticket", exact=True).click()
                page.get_by_role("form", name="Assign ticket").get_by_role("combobox").select_option(label="Analyst")
                page.get_by_role("button", name="Save assignee", exact=True).click()
                expect(page.get_by_text("Assigned to Analyst")).to_be_visible()
                expect(page.get_by_role("heading", name="Check urgency")).to_be_visible()
                expect(page.get_by_text("Why this score?", exact=True)).to_be_visible(timeout=30000)
                expect(page.get_by_role("heading", name="Score drivers")).not_to_be_visible()
                page.get_by_text("Why this score?", exact=True).click()
                expect(page.get_by_role("heading", name="Score drivers")).to_be_visible()
                page.get_by_role("button", name="Find possible causes").click()
                expect(page.get_by_role("heading", name="Record your assessment")).to_be_visible(timeout=90000)
                if timeout_test:
                    expect(page.get_by_text("Language model timed out.", exact=False)).to_be_visible()
                else:
                    expect(page.get_by_text("Language model timed out.", exact=False)).not_to_be_visible()
                expected_cause = page.locator(".hypothesis").filter(has=page.get_by_role(
                    "heading", name="Checkout connection pool saturation", exact=True))
                expect(expected_cause).to_be_visible()
                expected_cause.get_by_role("button").first.click()
                expect(page.get_by_role("dialog")).to_be_visible()
                expect(page.get_by_role("dialog").locator("blockquote")).to_contain_text("checkout connection pool saturation")
                page.get_by_role("dialog").get_by_role("button", name="Close", exact=True).click()
                page.get_by_role("button", name="Use this finding").click()
                expect(page.get_by_text("Finding accepted", exact=True)).to_be_visible()
                page.screenshot(path=RUNTIME / f"{output_name}-browser.png", full_page=True)
                page.get_by_role("button", name="Send to Specialist", exact=True).click()
                expect(page.get_by_role("form", name="Send to Specialist").get_by_role("combobox")).to_contain_text(
                    "Administrator · L3")
                page.get_by_label("Why is additional help needed?").fill("Escalate after reviewing pool saturation evidence")
                page.get_by_role("button", name="Confirm handoff to Specialist", exact=True).click()
                page.get_by_text("Activity history", exact=True).click()
                expect(page.get_by_text("Analyst · L1 → Specialist · L2")).to_be_visible()
                page.get_by_role("button", name="Incident queue", exact=True).first.click()
                page.get_by_role("button", name="New incident").click()
                page.get_by_label("Summary").fill("HTTP 504")
                page.get_by_role("button", name="Create incident", exact=True).click()
                page.set_viewport_size({"width": 390, "height": 844})
                page.get_by_role("button", name="Find possible causes").click()
                expect(page.get_by_text("Not enough evidence yet", exact=True)).to_be_visible(timeout=60000)
                page.get_by_role("button", name="Record what’s missing").click()
                page.get_by_label("What information is missing?").fill("Which page timed out and when?")
                page.get_by_role("button", name="Save assessment").click()
                expect(page.get_by_text("More information needed · Which page timed out and when?")).to_be_visible()
                page.get_by_role("button", name="Add incident details").click()
                expect(page.get_by_role("button", name="Save changes")).to_be_visible()
                page.get_by_role("button", name="Cancel", exact=True).click()
                ticket_url = url + "/api/v1/tickets/RET-0002"
                deadline = datetime.fromisoformat(page.request.get(ticket_url).json()["deadline"])
                timer = page.get_by_role("timer")
                page.route(ticket_url, lambda route: route.abort())
                page.clock.set_system_time(deadline - timedelta(seconds=10))
                page.clock.run_for(1000)
                expect(timer).to_have_text(re.compile(r"^\d+s remaining$"))
                before = timer.inner_text()
                page.clock.run_for(2000)
                assert timer.inner_text() != before, "Countdown stalled without an API response"
                page.clock.fast_forward(13000)
                expect(timer).to_have_text(re.compile(r"^\d+s overdue$"))
                page.unroute(ticket_url)
                page.get_by_role("button", name="Start work", exact=True).click()
                page.get_by_role("button", name="Mark fixed", exact=True).click()
                page.get_by_label("What fixed it?").fill("The page is responding again.")
                page.get_by_role("button", name="Confirm fix", exact=True).click()
                expect(page.get_by_text("Resolved on time", exact=True)).to_be_visible()
                resolution = page.get_by_text("First resolved in", exact=False)
                before = resolution.inner_text()
                page.clock.run_for(3000)
                expect(resolution).to_have_text(before)
                expect(timer).to_have_count(0)
                page.get_by_role("button", name="Incident queue", exact=True).first.click()
                queue_timer = page.get_by_role("row").filter(has_text="RET-0001").get_by_role("timer")
                expect(queue_timer).to_contain_text("overdue")
                before = queue_timer.inner_text()
                page.clock.run_for(2000)
                assert queue_timer.inner_text() != before, "Queue countdown stalled"
                page.get_by_role("button", name="Run guided demo").click()
                expect(page.get_by_role("heading", name="Guided demo")).to_be_visible()
                expect(page.get_by_role("button", name="Open sample ticket")).to_be_visible(timeout=90000)
                expect(page.get_by_text("The sample ticket is now with Level 2 support.", exact=True)).to_be_visible()
                page.get_by_role("button", name="View evidence").click()
                expect(page.get_by_role("dialog").locator("blockquote")).to_contain_text("checkout connection pool saturation")
                page.get_by_role("dialog").get_by_role("button", name="Close", exact=True).click()
                page.get_by_role("button", name="Open sample ticket").click()
                expect(page.get_by_role("heading", name="[Demo] Checkout gets stuck after clicking Pay")).to_be_visible()
                page.get_by_text("Activity history", exact=True).click()
                expect(page.get_by_text("Analyst · L1 → Specialist · L2")).to_be_visible()
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=15)
    rca_mode = "timeout fallback" if timeout_test else "local RCA"
    print(f"Browser workflow passed: scoring, {rca_mode}, review, escalation, and live deadline and resolution checks.")


if __name__ == "__main__":
    main()
