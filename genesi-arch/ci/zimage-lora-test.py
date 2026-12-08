#!/usr/bin/env python3
"""Z-Image in the Monitor's Image page: its LoRAs, and what it does with a picture.

Two user reports from a real install (Z-Image Turbo downloaded):

  1. Every Z-Image Turbo LoRA from Hugging Face was listed as "unknown base"
     and never offered. detect_lora_family() only looked for the refiner
     blocks (context_refiner / noise_refiner), which almost no trainer
     touches: ai-toolkit -- most Z-Image LoRAs on the Hub -- writes only
     `diffusion_model.layers.N.attention.to_q...`, some files are
     feed-forward only, others use the fused `attention.qkv`, and
     kohya/musubi write `lora_unet_layers_N_...`. The layouts below are the
     real key names and shapes read from the headers of published LoRAs
     (ostris, renderartist, Shakker-Labs, bdsqlsz, ...), not invented ones.
     LoRAs already imported as "unknown" are re-read on `lora list`.

  2. "Nowhere to attach a picture for it to base itself on." By design for
     REFERENCE pictures: Z-Image (Turbo and base) is a text-to-image model,
     never trained on reference inputs, so the catalog gives it one picture
     at most and the tool refuses extra ones. But it CAN redraw a picture
     (img2img) -- the page used to hide the whole section in Generate,
     saying nothing. Now it says why and offers "Start from a picture".

No GPU, no engine, no network.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import struct
import sys
import tempfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent / "packages" / "genesi-ai-mode"
TOOL = PKG / "genesi-ai-image"
PAGE = PKG / "monitor" / "ImagePage.qml"

failures = []


def check(cond, what, why=""):
    if cond:
        print("  ok   " + what)
    else:
        print("  FAIL " + what)
        if why:
            print("         " + str(why)[:600])
        failures.append(what)


def load_tool():
    loader = importlib.machinery.SourceFileLoader("genesi_ai_image", str(TOOL))
    spec = importlib.util.spec_from_loader("genesi_ai_image", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def run(mod, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            rc = mod.main(list(argv) + ["--json"])
        except SystemExit as e:
            rc = e.code
    events = []
    for line in buf.getvalue().splitlines():
        line = line.strip()
        if line:
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
    return rc, events


def write_lora(path, tensors):
    """tensors: {name: shape}. Writes a real safetensors header + zeroed data."""
    hdr, off = {}, 0
    for name, shape in tensors.items():
        n = 2
        for d in shape:
            n *= d
        hdr[name] = {"dtype": "F16", "shape": shape, "data_offsets": [off, off + n]}
        off += n
    hdr["__metadata__"] = {"format": "pt"}
    raw = json.dumps(hdr).encode()
    Path(path).write_bytes(struct.pack("<Q", len(raw)) + raw + b"\0" * off)


def lora_pair(prefix, down, up, rank=4, alpha=False, style="peft"):
    a, b = (".lora_A.weight", ".lora_B.weight") if style == "peft" else (".lora_down.weight", ".lora_up.weight")
    t = {prefix + a: [rank, down], prefix + b: [up, rank]}
    if alpha:
        t[prefix + ".alpha"] = []
    return t


def layout(blocks):
    t = {}
    for b in blocks:
        t.update(b)
    return t


D = 3840          # Z-Image hidden size
FF = 10240        # Z-Image feed-forward width
L2 = 2304         # Lumina-Image 2.0 hidden size (same block layout)

ZIMAGE = {
    # ai-toolkit (ostris) -- the bulk of Z-Image Turbo LoRAs on the Hub
    "ai-toolkit": layout([lora_pair("diffusion_model.layers.%d.attention.%s" % (i, p), D, D)
                          for i in range(2) for p in ("to_q", "to_k", "to_v", "to_out.0")]
                         + [lora_pair("diffusion_model.layers.0.feed_forward.w1", D, FF),
                            lora_pair("diffusion_model.layers.0.adaLN_modulation.0", 256, 4 * D)]),
    # ComfyUI-native names: fused qkv + out, with alphas
    "fused-qkv": layout([lora_pair("diffusion_model.layers.0.attention.qkv", D, 3 * D, alpha=True),
                         lora_pair("diffusion_model.layers.0.attention.out", D, D, alpha=True),
                         lora_pair("diffusion_model.layers.0.adaLN_modulation.0", 256, 4 * D, alpha=True)]),
    # feed-forward + modulation only (no attention at all)
    "ffn-only": layout([lora_pair("diffusion_model.layers.%d.feed_forward.w%d" % (i, w), D, FF)
                        for i in range(2) for w in (1, 2, 3)]
                       + [lora_pair("diffusion_model.layers.0.adaLN_modulation.0", 256, 4 * D)]),
    # diffusers / PEFT
    "diffusers": layout([lora_pair("transformer.layers.0.attention.%s" % p, D, D)
                         for p in ("to_q", "to_k", "to_v", "to_out.0")]),
    # kohya / musubi-tuner, main blocks only
    "kohya": layout([lora_pair("lora_unet_layers_0_attention_%s" % p, D, D, alpha=True, style="kohya")
                     for p in ("to_q", "to_k", "to_v", "to_out_0")]
                    + [lora_pair("lora_unet_layers_0_feed_forward_w2", FF, D, alpha=True, style="kohya")]),
    # kohya with the refiners (the only layout the old detector knew)
    "kohya-refiner": layout([lora_pair("lora_unet_context_refiner_0_attention_to_q", D, D, alpha=True,
                                       style="kohya")]),
}

NOT_ZIMAGE = {
    # Lumina-Image 2.0: Z-Image's block names at another width -- would not load
    "lumina2": ("", layout([lora_pair("diffusion_model.layers.0.attention.qkv", L2, 3 * L2),
                            lora_pair("diffusion_model.layers.0.attention.out", L2, L2)])),
    # a Qwen3 text-encoder LoRA: `layers.N` too, but self_attn
    "qwen3-te": ("", layout([lora_pair("model.layers.0.self_attn.q_proj", 2560, 4096),
                             lora_pair("model.layers.0.mlp.up_proj", 2560, 9728)])),
    # the other families must keep their answer
    "sd15": ("sd15", layout([lora_pair("lora_unet_down_blocks_0_attentions_0_transformer_blocks_0_attn1_to_q",
                                       320, 320, style="kohya"),
                             lora_pair("lora_te_text_model_encoder_layers_0_self_attn_q_proj", 768, 768,
                                       style="kohya")])),
    "sdxl": ("sdxl", layout([lora_pair("lora_unet_input_blocks_4_1_proj_in", 640, 640, style="kohya"),
                             lora_pair("lora_te2_text_model_encoder_layers_0_mlp_fc1", 1280, 5120,
                                       style="kohya")])),
    "flux": ("flux", layout([lora_pair("diffusion_model.double_blocks.0.img_attn.qkv", 3072, 9216)])),
    "qwen": ("qwen", layout([lora_pair("transformer_blocks.0.img_mod.1", 3072, 18432)])),
    "wan": ("wan-14b", layout([lora_pair("diffusion_model.blocks.0.self_attn.q", 5120, 5120)])),
}

tmp = Path(tempfile.mkdtemp(prefix="genesi-zimage-lora-test-"))
for k, sub in (("GENESI_IMAGE_MODELS_DIR", "models"), ("GENESI_IMAGE_OUTPUT_DIR", "out"),
               ("GENESI_IMAGE_CACHE_DIR", "cache"), ("GENESI_IMAGE_RUNTIME_DIR", "run")):
    os.environ[k] = str(tmp / sub)
mod = load_tool()

print("== Z-Image LoRA layouts ==")
for name, tensors in ZIMAGE.items():
    f = tmp / ("zi-%s.safetensors" % name)
    write_lora(f, tensors)
    got = mod.detect_lora_family(str(f))
    check(got == "zimage", "a %s Z-Image LoRA reads as Z-Image" % name, got)
for name, (want, tensors) in NOT_ZIMAGE.items():
    f = tmp / ("other-%s.safetensors" % name)
    write_lora(f, tensors)
    got = mod.detect_lora_family(str(f))
    check(got == want, "a %s LoRA reads as %r, not Z-Image" % (name, want), got)

print("== import, list, use ==")
zt = mod.model_by_id("z-image-turbo")
check(zt is not None and "zimage" in mod.LORA_FAMILIES.get(zt.get("family"), []),
      "Z-Image Turbo takes Z-Image LoRAs")
rc, ev = run(mod, "lora", "import", str(tmp / "zi-ai-toolkit.safetensors"), "--name", "Pixel Art ZIT")
check(rc == 0 and ev and ev[-1].get("family") == "zimage" and "not recognized" not in ev[-1].get("text", ""),
      "importing an ai-toolkit Z-Image LoRA records it as Z-Image", ev[-1:])

# An entry imported by an older Monitor, when this layout read as unknown.
old = mod.load_loras()
os.makedirs(mod.models_dir(), exist_ok=True)
stale = mod.LORA_PREFIX + "old-zimage.safetensors"
write_lora(Path(mod.models_dir()) / stale, ZIMAGE["fused-qkv"])
old.append({"id": "old-zimage", "name": "Old", "file": stale, "family": "", "trigger": "", "weight": 0.8})
mod.save_loras(old)
rc, ev = run(mod, "lora", "list")
items = {x["id"]: x for x in (ev[0] if ev else [])}
check(items.get("old-zimage", {}).get("family") == "zimage",
      "a LoRA imported as unknown before this fix is recognized on the next list", items.get("old-zimage"))
saved = {x["id"]: x for x in mod.load_loras()}
check(saved.get("old-zimage", {}).get("family") == "zimage" and "present" not in saved["old-zimage"],
      "...and that answer is saved, without the list-only fields", saved.get("old-zimage"))


class Out:
    def __init__(self):
        self.events = []

    def event(self, kind, **kw):
        self.events.append(dict(kw, event=kind))


o = Out()
chosen = mod.resolve_loras(zt, "generate", ["pixel-art-zit:0.7", "old-zimage"], o)
check(chosen is not None and len(chosen) == 2 and chosen[0][1] == 0.7,
      "Z-Image Turbo accepts both LoRAs in a run", (chosen, o.events))
chosen = mod.resolve_loras(zt, "img2img", ["pixel-art-zit"], o)
check(chosen is not None and len(chosen) == 1, "...and when it redraws a picture too", o.events)
write_lora(tmp / "xl.safetensors", NOT_ZIMAGE["sdxl"][1])
run(mod, "lora", "import", str(tmp / "xl.safetensors"), "--name", "XL Detail")
o = Out()
check(mod.resolve_loras(zt, "generate", ["xl-detail"], o) is None
      and o.events and o.events[-1].get("code") == "lora-mismatch",
      "an SDXL LoRA is still refused on Z-Image Turbo", o.events)

print("== Z-Image and pictures ==")
for mid in ("z-image-turbo", "z-image"):
    m = mod.model_by_id(mid)
    check("img2img" in m["caps"] and "edit" not in m["caps"],
          "%s redraws a picture (img2img) and is not an instruction editor" % mid, m["caps"])
    check(mod.max_refs(m) == 1 and mod.model_state(m)["max_refs"] == 1,
          "%s is given one picture at most -- it has no reference input" % mid)

def png_bytes(w, h):
    raw = b"".join(b"\x00" + b"\x80\x80\x80" * w for _ in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


src = tmp / "src.png"
src.write_bytes(png_bytes(64, 64))
# Not downloaded here: the refusal must come before anything is loaded.
mod.variant_ready = lambda m, v: True
mod.find_engine = lambda: str(src)
args = ["generate", "--model", "z-image-turbo", "--mode", "img2img", "--ref", str(src),
        "--prompt", "x", "--extra-ref", str(src)]
rc, ev = run(mod, *args)
check(rc == 2 and ev and ev[-1].get("code") in ("refs-unsupported", "too-many-refs"),
      "an extra reference picture for Z-Image is refused with a reason, not silently dropped", ev[-1:])


def strip_comments(qml):
    # Guards that grep text pass on their own comments: only code counts.
    out = []
    for line in qml.split("\n"):
        s = re.sub(r'"(?:[^"\\]|\\.)*"', lambda m: "S" * len(m.group(0)), line)
        i = s.find("//")
        out.append(line if i < 0 else line[:i])
    return "\n".join(out)


raw_page = PAGE.read_text(encoding="utf-8")
page = strip_comments(raw_page)
at = raw_page.find("── reference pictures, for the editors")
first = raw_page.count("\n", 0, at) if at >= 0 else -1
block = "\n".join(page.split("\n")[first:first + 160]) if first >= 0 else ""
vis = re.search(r"ColumnLayout\s*\{\s*visible:\s*([^\n]+)", block)
check(vis and 'root.mode === "generate"' in vis.group(1) and "refSlots" not in vis.group(1),
      "the reference section is shown in Generate even for a model that takes none",
      vis.group(1) if vis else "section not found")
check("function refNote(" in page and re.search(r"text:\s*root\.refNote\(", block),
      "a model without reference input says so, in words")
note = page[page.find("function refNote("):page.find("function refNumber(")]
check('has(m.caps, "img2img")' in note and "trained on text alone" in note and "treinado só com texto" in note,
      "...and the words say why (text-only training) and what it can do (redraw one picture)")
btn = re.search(r"GButton\s*\{[^}]*Start from a picture[^}]*\}", block, re.S)
check(btn and 'has(root.activeModel().caps, "img2img")' in btn.group(0) and "pickDialog.open()" in btn.group(0),
      "Generate offers 'Start from a picture' on an img2img model, opening the picture chooser",
      btn.group(0) if btn else "button not found")
setsrc = page[page.find("function setSource("):page.find("function useAsSource(")]
check('if (mode === "generate") mode = "edit"' in setsrc,
      "choosing a picture in Generate moves to Edit, where it is redrawn")

print()
if failures:
    print("%d check(s) FAILED" % len(failures))
    sys.exit(1)
print("all checks passed")
