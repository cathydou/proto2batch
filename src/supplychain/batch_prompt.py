"""Local page that asks the engineer which batch count to use, then reruns the case."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from supplychain.__main__ import project_root, run

CASE = Path("cases/esp32_desktop_robot_1000")
CHOICES = (1000, 500)
PORT = 8765


def page(body):
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Confirm the batch quantity</title>
<style>
  body {{ margin: 0; background: #f3efe7; color: #1c1915; font: 18px/1.5 Georgia, "Songti SC", serif; }}
  main {{ max-width: 760px; margin: 72px auto; padding: 0 24px 80px; }}
  h1 {{ margin: 0 0 12px; font-size: 40px; font-weight: 500; letter-spacing: -0.03em; }}
  p.lead {{ margin: 0 0 28px; font-size: 20px; }}
  .pair {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
  .card {{ background: #fff; border: 1px solid #e3d9cc; border-radius: 18px; padding: 22px 24px 18px; }}
  .card span {{ display: block; font: 12px/1.4 ui-sans-serif, sans-serif; letter-spacing: 0.12em; color: #8a7d70; }}
  .card strong {{ display: block; margin-top: 10px; font-size: 64px; font-weight: 500; letter-spacing: -0.04em; }}
  .card em {{ font-style: normal; font-size: 18px; color: #6d6258; }}
  form {{ display: flex; gap: 12px; margin-top: 28px; }}
  button {{ appearance: none; border: 0; border-radius: 999px; padding: 16px 22px; font: 16px/1 ui-sans-serif, sans-serif; cursor: pointer; }}
  button.yes {{ background: #1c1915; color: #fff; }}
  button.no {{ background: #fff; color: #1c1915; border: 1px solid #d8cec2; }}
  a {{ color: #1c1915; }}
  @media (max-width: 700px) {{ .pair, form {{ display: block; }} .card, button {{ margin-top: 12px; }} }}
</style>
</head>
<body>
<main>
{body}
</main>
</body>
</html>
"""


def ask_body():
    return """
<h1>Confirm the batch quantity</h1>
<p class="lead">The requirements page says 1,000 finished units. The BOM notes say 500. Choose one of these two counts.</p>
<div class="pair">
  <div class="card"><span>Requirements page</span><strong>1000</strong><em>finished units</em></div>
  <div class="card"><span>BOM notes</span><strong>500</strong><em>finished units</em></div>
</div>
<form method="post" action="/confirm">
  <button class="yes" type="submit" name="batch_qty" value="500">Continue with 500</button>
  <button class="no" type="submit" name="batch_qty" value="1000">Continue with 1,000</button>
</form>
"""


def done_body(choice):
    return f"""
<h1>Continued with {choice}</h1>
<p class="lead">Question: the requirements page says 1,000 finished units, and the BOM notes say 500. Which count should this run use?<br>Answer: {choice}</p>
<p>Purchase quantities use {choice} finished units, times each line's quantity and scrap allowance. The inquiry packs are written.</p>
<p><a href="/report">Open the report</a></p>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/report":
            report = project_root(CASE.resolve()) / "out" / CASE.name / "report.html"
            if not report.is_file():
                self._send(404, "The report is not written yet.")
                return
            data = report.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self._send(200, page(ask_body()))

    def do_POST(self):
        if self.path != "/confirm":
            self._send(404, "That page is not here.")
            return
        size = int(self.headers.get("Content-Length", "0"))
        fields = parse_qs(self.rfile.read(size).decode("utf-8"))
        raw = (fields.get("batch_qty") or [""])[0]
        if raw not in {str(item) for item in CHOICES}:
            self._send(400, page("<h1>The only counts are 1,000 and 500.</h1>"))
            return
        choice = int(raw)
        target = CASE / "batch_choice.yaml"
        target.write_text(f"batch_qty: {choice}\n", encoding="utf-8")
        code = run(CASE)
        if code != 0:
            self._send(500, page("<h1>The inquiry packs were not written.</h1>"))
            return
        self._send(200, page(done_body(choice)))

    def _send(self, status, text):
        data = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        return


def main():
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"http://127.0.0.1:{PORT}/")
    server.serve_forever()


if __name__ == "__main__":
    main()
