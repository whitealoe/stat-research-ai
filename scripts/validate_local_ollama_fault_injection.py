"""현재 Ollama를 중단하지 않고 임시 localhost 모의 endpoint의 연결 장애·복구를 확인합니다."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ollama

from stat_research_ai.analysis.summarizer import SummarizerError, parse_model_json


class OllamaStub(BaseHTTPRequestHandler):
    def do_GET(self):
        body = {"models": [{"name": "fault-test:latest", "model": "fault-test:latest", "size": 10}]}
        self._send(body)

    def do_POST(self):
        _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self._send({"model": "fault-test:latest", "created_at": "2026-12-08T00:00:00Z",
                    "message": {"role": "assistant", "content": "this is not JSON"},
                    "done": True, "total_duration": 1000, "prompt_eval_count": 2,
                    "eval_count": 3, "prompt_eval_duration": 100, "eval_duration": 100})

    def _send(self, payload):
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            # 첫 unavailable 호출의 HTTP client timeout 이후 닫힌 소켓은 예상된 상태입니다.
            return

    def log_message(self, *_):
        return


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), OllamaStub)
    port = server.server_port
    client = ollama.Client(host=f"http://127.0.0.1:{port}", timeout=1.0)
    try:
        # 서버를 올리기 전의 실제 TCP 연결 실패를 확인합니다.
        try:
            client.list()
        except Exception as exc:
            print(f"unavailable_state=PASS ({type(exc).__name__})", flush=True)
        else:
            raise AssertionError("임시 endpoint가 시작되기 전에 연결이 성공했습니다.")

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        models = client.list().models
        if not any(item.model == "fault-test:latest" for item in models):
            raise AssertionError("복구 후 local stub 모델 목록을 받지 못했습니다.")
        print("recovered_state=PASS (isolated localhost Ollama protocol stub)", flush=True)

        response = client.chat(model="fault-test:latest", messages=[{"role": "user", "content": "test"}])
        try:
            parse_model_json(response.message.content)
        except SummarizerError:
            print("malformed_model_json=PASS (rejected by production JSON parser)", flush=True)
        else:
            raise AssertionError("잘못된 JSON을 정상 분석으로 허용했습니다.")
        return 0
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
