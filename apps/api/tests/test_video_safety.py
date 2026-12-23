import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.errors import ProductError
from app.services.video import probe


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="Install FFmpeg/ffprobe")
def test_video_external_playlist_cannot_fetch_network_or_local_references(tmp_path):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(404)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        path = tmp_path / "pretend-video.mp4"
        path.write_text(
            f"#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\nhttp://127.0.0.1:{server.server_port}/segment.ts\n#EXT-X-ENDLIST\n"
        )
        with pytest.raises(ProductError) as error:
            probe(path)
        assert error.value.code == "video_decode"
        assert requests == []
        # A file extension does not make a concat script a self-contained video.
        path.write_text("ffconcat version 1.0\nfile '/unrelated/local/file.mp4'\n")
        with pytest.raises(ProductError):
            probe(path)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
