"""Desktop loopback OAuth receiver. Run locally, never on a remote browser host."""
import hmac
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

REDIRECT = "http://127.0.0.1:1455/auth/callback"


def main():
    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query)
            if (self.headers.get("Host") != "127.0.0.1:1455" or parsed.path != "/auth/callback"
                    or not hmac.compare_digest(query.get("state", [""])[0], state)):
                self.send_error(400)
                return
            self.server.result = "http://127.0.0.1:1455" + self.path
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b"Return to the terminal and complete Home Assistant setup.")

    # Listener binds only local loopback before the browser is opened.
    with HTTPServer(("127.0.0.1", 1455), Receiver) as server:
        server.result = None
        server.timeout = 1
        url = input("Paste the authorization URL from Home Assistant: ").strip()
        parsed = urlsplit(url)
        q = parse_qs(parsed.query)
        if (parsed.scheme, parsed.netloc, parsed.path) != (
                "https", "auth.openai.com", "/api/accounts/authorize"):
            raise SystemExit("Not the official OpenAI authorization URL.")
        if q.get("redirect_uri") != [REDIRECT] or len(q.get("state", [])) != 1:
            raise SystemExit("Invalid authorization parameters.")
        state = q["state"][0]
        webbrowser.open(url)
        deadline = time.monotonic() + 600
        while not server.result and time.monotonic() < deadline:
            server.handle_request()
        if not server.result:
            raise SystemExit("The sign-in attempt expired.")
        print("Paste this one-time address directly into your Home Assistant setup form:")
        print(server.result)
        print("Close this terminal after completing setup. Never post the address to chat or logs.")


if __name__ == "__main__":
    main()
