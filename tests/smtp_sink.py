"""A small local SMTP server for tests and QA servers: it speaks just enough SMTP (EHLO,
AUTH PLAIN/LOGIN, MAIL, RCPT, DATA) to check how the app signs in, sends, and handles
each kind of refusal, and keeps what it receives. Nothing leaves this machine."""
from __future__ import annotations

import base64
import socketserver
import threading
from email import message_from_bytes, policy


class FakeSmtpServer:
    """``rcpt`` maps an address to the reply its RCPT gets; ``data_reply`` answers DATA."""

    def __init__(self, *, username="placements", password="secret", rcpt=None, data_reply="250 2.0.0 queued",
                 host="127.0.0.1", port=0):
        self.username, self.password = username, password
        self.rcpt, self.data_reply = rcpt or {}, data_reply
        self.messages: list[tuple[list[str], bytes]] = []
        self.logins: list[str] = []
        fake = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                say = lambda line: self.wfile.write(line.encode() + b"\r\n")  # noqa: E731
                ask = lambda prompt: (say(f"334 {base64.b64encode(prompt).decode()}"),  # noqa: E731
                                      base64.b64decode(self.rfile.readline().strip()).decode())[1]
                say("220 fake.example ESMTP")
                recipients, signed_in = [], False
                while line := self.rfile.readline():
                    command = line.decode().strip()
                    words = command.split(" ")
                    verb = words[0].upper()
                    if verb in {"EHLO", "HELO"}:
                        self.wfile.write(b"250-fake.example\r\n250-AUTH PLAIN LOGIN\r\n250 SIZE 10000000\r\n")
                    elif verb == "AUTH":
                        method = words[1].upper() if len(words) > 1 else ""
                        if method == "PLAIN":
                            encoded = words[2] if len(words) > 2 else ask(b"")
                            _, user, secret = base64.b64decode(encoded).decode().split("\0")
                        elif method == "LOGIN":
                            user, secret = ask(b"Username:"), ask(b"Password:")
                        else:
                            say("504 5.5.4 Unrecognized authentication type")
                            continue
                        signed_in = (user, secret) == (fake.username, fake.password)
                        if signed_in:
                            fake.logins.append(user)
                        say("235 2.7.0 Accepted" if signed_in else "535 5.7.8 Authentication unsuccessful")
                    elif verb == "MAIL":
                        if fake.username and not signed_in:
                            say("530 5.7.0 Authentication required")
                            continue
                        recipients = []
                        say("250 2.1.0 OK")
                    elif verb == "RCPT":
                        address = command[command.index("<") + 1:command.index(">")]
                        reply = fake.rcpt.get(address, "250 2.1.5 OK")
                        if reply.startswith("250"):
                            recipients.append(address)
                        say(reply)
                    elif verb == "DATA":
                        say("354 Go ahead")
                        body = b""
                        while not body.endswith(b"\r\n.\r\n"):
                            chunk = self.rfile.readline()
                            if not chunk:
                                return
                            body += chunk
                        reply = fake.data_reply
                        if reply.startswith("250"):
                            fake.messages.append((recipients, body))
                        say(reply)
                    elif verb in {"RSET", "NOOP"}:
                        say("250 OK")
                    elif verb == "QUIT":
                        say("221 Bye")
                        return
                    else:
                        say("502 5.5.2 Not implemented")

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server((host, port), Handler)
        self.host, self.port = host, self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def received(self) -> list:
        """The delivered messages (email.message.EmailMessage), oldest first."""
        parsed = []
        for recipients, body in list(self.messages):
            lines = body[:-len(b".\r\n")].split(b"\r\n")
            raw = b"\r\n".join(line[1:] if line.startswith(b"..") else line for line in lines)  # undo dot-stuffing
            message = message_from_bytes(raw, policy=policy.default)
            message.recipients = recipients
            parsed.append(message)
        return parsed

    def close(self):
        self.server.shutdown()
        self.server.server_close()
