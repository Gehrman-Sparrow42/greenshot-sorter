import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import haiku_classifier
from haiku_classifier import MODEL, HaikuClassifier, _parse, _reply, _request
from routing import Route, Routing


def answer(subject="", installment="", site="", category=""):
    return json.dumps(
        {
            "category": category,
            "subject": subject,
            "installment": installment,
            "site": site,
            "quotes": {
                "category": subject,
                "subject": subject,
                "installment": installment,
                "site": site,
            },
        }
    )


class ClassifierTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.router = Routing(self.root)
        self.local = Route(("Browser", "Unsorted"), "ambiguous", True)
        self.image = self.root / "one.png"
        Image.new("RGB", (4, 4), "red").save(self.image)

    def test_same_generic_title_different_images(self):
        calls = []

        def request(prompt, image=None, **kwargs):
            calls.append(image)
            color = Image.open(io.BytesIO(image)).getpixel((0, 0))
            return answer(
                "Alpha" if color[0] > color[2] else "Beta",
                "Chapter 4",
                "Example",
                "Manga",
            )

        classifier = HaikuClassifier(self.router, request=request)
        other = self.root / "two.bmp"
        Image.new("RGB", (4, 4), "blue").save(other)
        self.assertEqual(
            classifier.resolve("Browser", self.image, self.local).parts[2], "Alpha"
        )
        self.assertEqual(
            classifier.resolve("Browser", other, self.local).parts[2], "Beta"
        )
        classifier.resolve("Browser", self.image, self.local)
        self.assertEqual(len(calls), 2)

    def test_malformed_unavailable_and_unreadable_return_local(self):
        for outcome, cools_down in (
            ({"return_value": "bad json"}, False),  # Only this capture is affected.
            ({"side_effect": TimeoutError()}, True),
            ({"side_effect": RuntimeError("Not logged in")}, True),
        ):
            classifier = HaikuClassifier(self.router, request=Mock(**outcome))
            self.assertEqual(
                classifier.resolve("Browser", self.image, self.local), self.local
            )
            self.assertEqual(classifier.retry_at > 0, cools_down)
        classifier = HaikuClassifier(self.router, request=lambda *a, **k: answer())
        self.assertEqual(
            classifier.resolve("Browser", self.root / "missing.png", self.local),
            self.local,
        )

    def test_evidence_and_paths(self):
        self.assertEqual(
            _parse(answer("../escape", category="Manga")), {"category": "Manga"}
        )
        unsupported = json.loads(answer("Invented", category="Manga"))
        unsupported["quotes"]["subject"] = "Something else"
        self.assertNotIn("subject", _parse(json.dumps(unsupported)))
        classifier = HaikuClassifier(
            self.router,
            request=lambda *a, **k: answer(
                "Moonlit Teapot", "Episode 8", category="Manga"
            ),
        )
        result = classifier.resolve("Moonlit Teapot Episode 8", self.image, self.local)
        self.assertEqual(
            result.parts, ("Browser", "Manga", "Moonlit Teapot", "Episode 8")
        )

    def test_generic_subject_is_not_used_as_a_folder(self):
        request = Mock(return_value=answer("Greenshot", category="Gaming"))
        classifier = HaikuClassifier(self.router, request=request)
        self.assertEqual(
            classifier.resolve("Greenshot", self.image, self.local), self.local
        )

    def test_native_and_browser_categories_preserve_context(self):
        classifier = HaikuClassifier(
            self.router, request=lambda *a, **k: answer("My Game", category="Gaming")
        )
        native = Route((), "unknown", True)
        self.assertEqual(
            classifier.resolve("My Game", self.image, native).parts,
            ("Games", "My Game"),
        )
        self.assertEqual(
            classifier.resolve("My Game", self.image, self.local).parts,
            ("Browser", "Gaming", "My Game"),
        )

    def test_browser_name_or_repeated_subject_is_not_a_site(self):
        for local, title, subject, site, category, expected in (
            (Route((), "unknown", True), "MyGame", "MyGame", "MyGame", "Gaming",
             ("Games", "MyGame")),
            (self.local, "Plans — Ablaze Floorp", "Plans", "Ablaze Floorp", "Video",
             ("Browser", "Video", "Plans")),
        ):
            reply = answer(subject, site=site, category=category)
            classifier = HaikuClassifier(self.router, request=Mock(return_value=reply))
            self.assertEqual(
                classifier.resolve(title, self.image, local).parts, expected
            )

    def test_partial_manga_site_and_player_are_preserved(self):
        classifier = HaikuClassifier(
            self.router,
            request=lambda *a, **k: answer(
                "Moonlit Teapot", "Chapter 9", category="Manga"
            ),
        )
        partial = Route(
            ("Browser", "Manga", "MangaDex"), "manga site without series", True
        )
        self.assertEqual(
            classifier.resolve("Moonlit Teapot Chapter 9", self.image, partial).parts,
            ("Browser", "Manga", "Moonlit Teapot", "Chapter 9", "MangaDex"),
        )
        player = HaikuClassifier(
            self.router, request=lambda *a, **k: answer("A Film", category="Media")
        )
        self.assertEqual(
            player.resolve(
                "A Film", self.image, Route(("PotPlayer",), "player", True)
            ).parts,
            ("PotPlayer", "A Film"),
        )

    def test_image_can_identify_browser_from_a_generic_native_title(self):
        local = self.router.classify("Greenshot")

        def request(prompt, image=None, **kwargs):
            return answer("Example Series", "Chapter 8", "MangaDex", "Manga")

        result = HaikuClassifier(self.router, request=request).resolve(
            "Greenshot", self.image, local
        )
        self.assertEqual(
            result.parts,
            ("Browser", "Manga", "Example Series", "Chapter 8", "MangaDex"),
        )
        self.assertEqual(result.reason, "Haiku image evidence")

    def test_unreadable_image_does_not_suspend_provider(self):
        self.image.write_bytes(b"invalid PNG data")
        classifier = HaikuClassifier(
            self.router, request=lambda *args, **kwargs: answer()
        )
        self.assertEqual(
            classifier.resolve("New tab", self.image, self.local), self.local
        )
        self.assertEqual(classifier.retry_at, 0)

    def test_resolved_local_route_never_calls_provider(self):
        classifier = HaikuClassifier(
            self.router, request=lambda *a, **k: self.fail("unexpected request")
        )
        local = Route(("Known",), "local")
        self.assertEqual(classifier.resolve("Known", self.image, local), local)

    def test_request_uses_haiku_without_tools_or_inherited_credentials(self):
        events = [
            {"type": "assistant", "message": {"model": MODEL}},
            {"type": "result", "subtype": "success", "result": "{}"},
        ]
        output = "\n".join(map(json.dumps, events))
        inherited = {
            "ANTHROPIC_API_KEY": "test-value",
            "CLAUDE_CODE_SESSION_ID": "test-value",
            "CLAUDE_CONFIG_DIR": "C:/config",
        }
        with (
            patch.dict("os.environ", inherited),
            patch.object(haiku_classifier, "_executable", return_value="claude"),
            patch.object(
                haiku_classifier.subprocess, "run", return_value=Mock(stdout=output)
            ) as run,
        ):
            self.assertEqual(_request("hi", b"pixels"), "{}")
        command, options = run.call_args.args[0], run.call_args.kwargs
        self.assertEqual(command[command.index("--model") + 1], "claude-haiku-5-5")
        self.assertEqual(command[command.index("--effort") + 1], "medium")
        self.assertEqual(command[command.index("--tools") + 1], "")
        self.assertNotIn("ANTHROPIC_API_KEY", options["env"])
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", options["env"])
        self.assertEqual(options["env"]["CLAUDE_CONFIG_DIR"], "C:/config")
        content = json.loads(options["input"])["message"]["content"]
        self.assertEqual(
            [block["type"] for block in content],
            ["image", "text"],
        )

    def test_reply_rejects_errors_other_models_and_missing_results(self):
        def output(model=MODEL, **result):
            events = [
                {"type": "assistant", "message": {"model": model}},
                {"type": "result", "subtype": "success", "result": "{}"} | result,
            ]
            return "\n".join(map(json.dumps, events))

        self.assertEqual(_reply(output()), "{}")
        for text, message in (
            (output(is_error=True, result="Not logged in"), "Not logged in"),
            (output(model="claude-other"), "not confirmed"),
            ("", "without a result"),
        ):
            with self.assertRaisesRegex(RuntimeError, message):
                _reply(text)

    def test_request_timeout_is_reported_as_timeout(self):
        expired = haiku_classifier.subprocess.TimeoutExpired("claude", 1)
        with (
            patch.object(haiku_classifier, "_executable", return_value="claude"),
            patch.object(haiku_classifier.subprocess, "run", side_effect=expired),
            self.assertRaises(TimeoutError),
        ):
            _request("hi", b"pixels", timeout=1)

    def test_grouped_known_folder_reused_by_classifier(self):
        (self.root / "Games" / "Onimusha").mkdir(parents=True)
        router = Routing(self.root)
        classifier = HaikuClassifier(
            router, request=lambda *a, **k: answer("Onimusha", category="Gaming")
        )
        result = classifier.resolve("Onimusha", self.image, Route((), "unknown", True))
        self.assertEqual(result.parts, ("Games", "Onimusha"))


if __name__ == "__main__":
    unittest.main()
