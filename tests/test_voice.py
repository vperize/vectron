"""Tests for downloading his voice. They need no network and no speech model."""
import contextlib
import hashlib
import io
import os
import sys
import tarfile
import tempfile
import types
import unittest
from unittest import mock

import setup_app  # noqa: F401  first, because it decides which copy the rest comes from

import vector_voice

FILES = {"model.onnx": b"model" * 1000, "voices.bin": b"voices" * 1000, "tokens.txt": b"a 1\n"}


def archive(files, **extra):
    """The speech model's archive, packed anew each time, as bytes."""
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:bz2") as out:
        for name, data in {**extra, **files}.items():
            entry = tarfile.TarInfo(f"{vector_voice.MODEL}/{name}")
            entry.size = len(data)
            out.addfile(entry, io.BytesIO(data))
    return packed.getvalue()


class Download(unittest.TestCase):
    def setUp(self):
        place = tempfile.TemporaryDirectory()
        self.addCleanup(place.cleanup)
        self.folder = os.path.join(place.name, "voice")
        hashes = {name: hashlib.sha256(data).hexdigest() for name, data in FILES.items()}
        for what in mock.patch.object(vector_voice, "FOLDER", self.folder), mock.patch.object(vector_voice, "MODEL_FILES", hashes):
            what.start()
            self.addCleanup(what.stop)

    def install(self, sent):
        reply = io.BytesIO(sent)
        reply.headers = {"Content-Length": str(len(sent))}
        with mock.patch("urllib.request.urlopen", return_value=reply) as asked, contextlib.redirect_stdout(io.StringIO()):
            vector_voice.install()
        return asked

    def installed(self):
        found = {}
        for name in os.listdir(self.folder):
            with open(os.path.join(self.folder, name), "rb") as source:
                found[name] = source.read()
        return found

    def test_an_archive_that_was_packed_again_installs(self):
        for extra in {}, {"README.md": b"new"}:
            with self.subTest(extra=extra):
                self.install(archive(FILES, **extra))
                self.assertEqual(self.installed(), FILES)
                self.install(b"").assert_not_called()  # it is there already
                for name in FILES:
                    os.remove(os.path.join(self.folder, name))

    def test_changed_missing_or_damaged_files_are_refused(self):
        whole = archive(FILES)
        for why, sent in {"changed": archive({**FILES, "tokens.txt": b"b 1\n"}),
                          "missing": archive({"model.onnx": FILES["model.onnx"]}),
                          "cut short": whole[:len(whole) // 2], "empty": b"", "not an archive": b"<html>Not found</html>"}.items():
            with self.subTest(why):
                with self.assertRaises(vector_voice.VoiceError):
                    self.install(sent)
                self.assertEqual(self.installed(), {})  # so the next try downloads it again
        self.install(whole)
        self.assertEqual(self.installed(), FILES)

    def test_a_full_disk_is_not_called_a_damaged_download(self):
        sent = archive(FILES)
        with mock.patch("tarfile.open", side_effect=OSError(28, "No space left on device")), self.assertRaises(OSError):
            self.install(sent)
        self.install(b"").assert_not_called()  # the download is still there, so it goes on from that
        self.assertEqual(self.installed(), FILES)


class Threads(unittest.TestCase):
    def test_how_much_of_the_processor_he_uses(self):
        used = []
        sherpa = types.SimpleNamespace(
            OfflineTtsKokoroModelConfig=lambda **_: None, GenerationConfig=None,
            OfflineTtsModelConfig=lambda num_threads, **_: used.append(num_threads),
            OfflineTtsConfig=lambda **_: types.SimpleNamespace(validate=lambda: True), OfflineTts=lambda _: None)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(vector_voice, "FOLDER", folder), \
                mock.patch.dict(sys.modules, sherpa_onnx=sherpa), mock.patch.object(vector_voice, "Phonemes"), \
                mock.patch.object(vector_voice.Speaker, "_blend", return_value="x.bin"):
            with open(os.path.join(folder, "tokens.txt"), "wb") as out:
                out.write(FILES["tokens.txt"])
            for cores in 1, 2, 4, 6, 16, None:
                with mock.patch("os.cpu_count", return_value=cores):
                    vector_voice.Speaker("sidekick").load()
        self.assertEqual(used, [1, 1, 3, 4, 4, 1])


if __name__ == "__main__":
    unittest.main()
