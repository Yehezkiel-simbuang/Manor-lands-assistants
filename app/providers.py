"""AI providers with an OpenAI-style API: model list, chat, and an image reading test.

    python -m app.providers list [provider]
    python -m app.providers add <name> <url> [api_key]
    python -m app.providers remove <name>
    python -m app.providers use <provider> <model>
    python -m app.providers test <provider> <model> [model ...]

The list is stored in providers.json and may be edited by hand.
"""

import argparse
import base64
import getpass
import io
import json
import random
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFont

from .lang import tr, use as use_language

ROOT = Path(__file__).resolve().parent.parent
PROVIDERS_FILE = ROOT / "providers.json"
RESULTS_FILE = ROOT / "data" / "vision_tests.json"


class ProviderError(Exception):
    """An error whose message is safe and useful to show to the user."""


@dataclass
class Reply:
    text: str
    model: str  # the model that answered; can differ from the requested one with combos
    usage: dict


@dataclass
class Provider:
    name: str
    base_url: str
    api_key: str = field(default="", repr=False)
    transport: httpx.BaseTransport | None = field(default=None, repr=False)

    def _request(self, method: str, path: str, **kwargs) -> dict:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            with httpx.Client(
                headers=headers,
                timeout=httpx.Timeout(120, connect=10),
                transport=self.transport,
            ) as client:
                res = client.request(method, self.base_url.rstrip("/") + path, **kwargs)
        except httpx.ConnectError:
            raise ProviderError(
                tr(f"Tidak bisa terhubung ke {self.base_url}. Periksa URL-nya dan pastikan servernya berjalan.",
                   f"Can't connect to {self.base_url}. Check the URL and make sure the server is running.")
            ) from None
        except httpx.TimeoutException:
            raise ProviderError(tr(f"{self.name} terlalu lama menjawab (timeout).", f"{self.name} took too long to answer (timeout).")) from None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as e:
            raise ProviderError(tr("Permintaan ke {0} gagal: {1}", "Request to {0} failed: {1}").format(self.name, self._redact(str(e)))) from None

        if res.status_code in (401, 403):
            raise ProviderError(
                tr(f"{self.name} menolak akses ({res.status_code}). Periksa API key-nya di halaman Model AI. ",
                   f"{self.name} refused access ({res.status_code}). Check its API key on the AI models page. ")
                + self._redact(res.text[:200])
            )
        if not res.is_success:
            raise ProviderError(f"{self.name} error {res.status_code}: {self._redact(res.text[:300])}")
        try:
            data = res.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ProviderError(tr(f"Jawaban {self.name} bukan JSON yang dikenal. Periksa URL-nya, mungkin kurang /v1.",
                                   f"{self.name} did not reply with valid JSON. Check the URL, it may be missing /v1."))
        return data

    def _redact(self, text: str) -> str:
        return text.replace(self.api_key, "***") if self.api_key else text

    def list_models(self) -> list[str]:
        items = self._request("GET", "/models").get("data")
        if not isinstance(items, list):
            raise ProviderError(tr(f"{self.name} tidak mengirim daftar model.", f"{self.name} did not send a model list."))
        return sorted({m["id"] for m in items if isinstance(m, dict) and m.get("id")})

    def chat(self, model: str, prompt: str, images: list[bytes] = (), system: str = "") -> Reply:
        """Send a prompt and PNG images to a model."""
        content: list[dict] = [
            {
                "type": "image_url",
                "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()},
            }
            for png in images
        ]
        content.append({"type": "text", "text": prompt})
        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": content})
        data = self._request(
            "POST", "/chat/completions", json={"model": model, "messages": messages, "stream": False}
        )
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError(tr(f"Format jawaban {self.name} tidak dikenal.", f"Unknown reply format from {self.name}.")) from None
        if not isinstance(text, str) or not text.strip():
            raise ProviderError(tr(f"{model} mengirim jawaban kosong.", f"{model} sent an empty reply."))
        return Reply(text, data.get("model") or model, data.get("usage") or {})


def load_config(path: Path = PROVIDERS_FILE) -> dict:
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {"active": {"provider": "", "model": ""}, "providers": []}
    except ValueError as e:
        raise ProviderError(tr(f"Format {path.name} salah: {e}", f"{path.name} is malformed: {e}")) from None
    if not isinstance(config, dict) or not isinstance(config.get("providers"), list):
        raise ProviderError(tr(f"{path.name} harus punya daftar 'providers'.", f"{path.name} must have a 'providers' list."))
    for p in config["providers"]:
        if not isinstance(p, dict) or not p.get("name") or not p.get("base_url"):
            raise ProviderError(tr(f"Tiap provider di {path.name} harus punya name dan base_url.", f"Every provider in {path.name} needs a name and base_url."))
    return config


def save_config(config: dict, path: Path = PROVIDERS_FILE) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def load_providers(path: Path = PROVIDERS_FILE) -> dict[str, Provider]:
    return {
        p["name"]: Provider(p["name"], p["base_url"], (p.get("api_key") or "").strip())
        for p in load_config(path)["providers"]
    }


def add_provider(name: str, base_url: str, api_key: str, path: Path = PROVIDERS_FILE) -> None:
    """Add a provider, or overwrite its URL and key when the name already exists."""
    config = load_config(path)
    entry = {"name": name, "base_url": base_url, "api_key": api_key}
    for i, p in enumerate(config["providers"]):
        if p["name"] == name:
            config["providers"][i] = {**p, **entry}
            break
    else:
        config["providers"].append(entry)
    save_config(config, path)


def remove_provider(name: str, path: Path = PROVIDERS_FILE) -> None:
    config = load_config(path)
    config["providers"] = [p for p in config["providers"] if p["name"] != name]
    if (config.get("active") or {}).get("provider") == name:
        config["active"] = {"provider": "", "model": ""}
    save_config(config, path)


def set_active(provider: str, model: str, path: Path = PROVIDERS_FILE) -> None:
    config = load_config(path)
    config["active"] = {"provider": provider, "model": model}
    save_config(config, path)


def get_active(path: Path = PROVIDERS_FILE) -> tuple[Provider, str]:
    """Read again on every call, so switching models needs no restart."""
    active = load_config(path).get("active") or {}
    provider = load_providers(path).get(active.get("provider"))
    if not provider or not active.get("model"):
        raise ProviderError(tr("Belum ada model aktif. Pilih dulu di halaman Model AI.", "No active model yet. Choose one on the AI models page."))
    return provider, active["model"]


# --- Image test ---------------------------------------------------------------

PROMPT = (
    "The image contains {count} number(s) of 5 digits each. Reply with only the numbers, "
    "in reading order (left to right, top to bottom), separated by commas. "
    "If you cannot see an image, reply NO IMAGE."
)


def make_test_image(size: tuple[int, int], font_size: int, count: int) -> tuple[bytes, list[str]]:
    numbers = [str(random.randint(10000, 99999)) for _ in range(count)]
    img = Image.new("RGB", size, (58, 50, 40))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(font_size)
    for i, number in enumerate(numbers):
        x = size[0] * (2 * i + 1) // (2 * count)
        draw.text((x, size[1] // 2), number, font=font, fill=(235, 225, 200), anchor="mm")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue(), numbers


def test_vision(provider: Provider, model: str) -> dict:
    """Test large digits (can it see images?), then small digits the size of the UI on a 1080p screen."""
    result = {"vision": False, "small_text": False, "answered_by": model, "answer": "", "error": ""}
    levels = [("vision", (640, 240), 90, 1), ("small_text", (1920, 1080), 16, 4)]
    try:
        for key, size, font_size, count in levels:
            png, expected = make_test_image(size, font_size, count)
            reply = provider.chat(model, PROMPT.format(count=count), [png])
            result["answered_by"] = reply.model
            result["answer"] = reply.text[:300]
            result[key] = re.findall(r"\d+", reply.text) == expected
            if not result[key]:
                break
    except ProviderError as e:
        result["error"] = str(e)
    result["tested_at"] = datetime.now().isoformat(timespec="seconds")
    return result


def load_results(path: Path = RESULTS_FILE) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def save_result(provider: str, model: str, result: dict, path: Path = RESULTS_FILE) -> None:
    saved = load_results(path)
    saved.setdefault(provider, {})[model] = result
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")


def describe(result: dict) -> str:
    """The word before the colon is a code read by the web page, so it is not translated."""
    if result["small_text"]:
        return "LOLOS: " + tr("bisa membaca gambar, termasuk angka kecil", "reads images, including small numbers")
    if result["vision"]:
        reason = result["error"] or tr("angka kecil salah terbaca", "small numbers are misread")
        return "SEBAGIAN: " + tr(f"bisa membaca gambar, tetapi {reason}", f"reads images, but {reason}")
    if result["error"]:
        return "ERROR: " + result["error"]
    return "TEKS: " + tr("tidak bisa melihat gambar, tetapi tetap bisa memberi saran dari angka di layar", "can't see images, but can still advise from the numbers on screen")


def format_table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [max(len(row[i]) for row in [headers, *rows]) for i in range(len(headers))]
    lines = [headers, ["-" * w for w in widths], *rows]
    return "\n".join(" | ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in lines)


def main() -> int:
    use_language("en")  # the command line is English only
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="python -m app.providers")
    sub = parser.add_subparsers(dest="command", required=True)
    p_list = sub.add_parser("list", help="list the available models")
    p_list.add_argument("provider", nargs="?")
    p_add = sub.add_parser("add", help="add or change a provider")
    p_add.add_argument("provider")
    p_add.add_argument("base_url")
    p_add.add_argument("api_key", nargs="?", help="asked for when left out")
    p_remove = sub.add_parser("remove", help="remove a provider")
    p_remove.add_argument("provider")
    p_use = sub.add_parser("use", help="choose the model to use")
    p_use.add_argument("provider")
    p_use.add_argument("model")
    p_test = sub.add_parser("test", help="test whether a model can read images")
    p_test.add_argument("provider")
    p_test.add_argument("models", nargs="+")
    args = parser.parse_args()

    try:
        return run(args)
    except ProviderError as e:
        print(e)
        return 1


def run(args: argparse.Namespace) -> int:
    if args.command == "add":
        key = args.api_key
        if key is None:
            key = getpass.getpass("API key (may be empty): ")
        add_provider(args.provider, args.base_url, key.strip())
        print(f"{args.provider} saved.")
        return 0

    providers = load_providers()
    if args.provider and args.provider not in providers:
        raise ProviderError(
            f"Provider '{args.provider}' does not exist. Choices: {', '.join(providers) or '(none)'}"
        )
    results = load_results()

    if args.command == "remove":
        remove_provider(args.provider)
        print(f"{args.provider} removed.")
        return 0

    if args.command == "use":
        set_active(args.provider, args.model)
        print(f"Active model: {args.provider} / {args.model}")
        result = results.get(args.provider, {}).get(args.model)
        print("  " + (describe(result) if result else "Not tested yet, run the test command first."))
        return 0

    ok = True
    if args.command == "list":
        active = load_config().get("active") or {}
        rows, errors = [], []
        for provider in [providers[args.provider]] if args.provider else providers.values():
            try:
                models = provider.list_models()
            except ProviderError as e:
                ok = False
                errors.append(f"[{provider.name}] {e}")
                continue
            for model in models:
                result = results.get(provider.name, {}).get(model)
                status = describe(result).split(":")[0] if result else "not tested"
                mark = "ACTIVE" if active == {"provider": provider.name, "model": model} else ""
                rows.append([provider.name, model, status, mark])
        print(format_table(["Provider", "Model", "Image test", "Status"], rows))
        for error in errors:
            print(error)
        return 0 if ok else 1

    for model in args.models:
        result = test_vision(providers[args.provider], model)
        save_result(args.provider, model, result)
        ok = ok and result["vision"]
        via = f" (answered by {result['answered_by']})" if result["answered_by"] != model else ""
        print(f"{model}{via}\n  {describe(result)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
