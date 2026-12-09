#!/usr/bin/env python3
"""The Image/Video tools against an OLD and a NEW image engine, and MOSS-Image.

genesi-ai-mode reaches a machine through [genesi]; the engine (genesi-sd-cpp,
genesi-sd-cpp-cuda) through [genesi-image]. They update separately, so for a
while a machine can run the new tool on the old engine or the other way round.
Moving the engine from build 929 to 1204 removed flags the Video page passed
(--high-noise-cfg-scale / --high-noise-sampling-method: 1204 shares one
sampler between Wan2.2's experts and refuses them) and added MOSS-Image, which
929 cannot load. So the tools ask the engine:

  * its build (from the package version) gates models that need a newer one,
    with a reason the page shows -- never a failure after loading gigabytes;
  * its --help says which flags it takes; a flag goes only to an engine that
    lists it, and an engine that cannot be asked keeps the old behaviour.

Also MOSS-Image itself: its parts (tokenizer.json included), the edit LoRA
that is part of the edit model (always on, downloaded and removed with it),
and MOSS LoRAs telling themselves apart from Z-Image ones.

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
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return rc, events


tmp = Path(tempfile.mkdtemp(prefix="genesi-engine-compat-"))
for k, sub in (("GENESI_IMAGE_MODELS_DIR", "models"), ("GENESI_IMAGE_OUTPUT_DIR", "out"),
               ("GENESI_IMAGE_CACHE_DIR", "cache"), ("GENESI_IMAGE_RUNTIME_DIR", "run")):
    os.environ[k] = str(tmp / sub)
mod = load_tool()

ENGINE = {"installed": True, "backend": "cuda", "devices": [], "package": "genesi-sd-cpp-cuda",
          "build": 929, "flags": []}
mod.engine_info = lambda: dict(ENGINE)
mod.find_engine = lambda: str(TOOL)

print("== asking the engine ==")
help_929 = "  --high-noise-sampling-method <s>   ...\n  --high-noise-cfg-scale <f>\n  --steps, -s\n"
help_1204 = "  --high-noise-diffusion-model <p>\n  --high-noise-steps <n>\n  --tokenizer <p>\n"


class R:
    def __init__(self, out):
        self.stdout, self.stderr, self.returncode = out, "", 0


real_run = mod.subprocess.run
mod.subprocess.run = lambda *a, **k: R(help_929)
f929 = mod._engine_flags("sd-cli")
mod.subprocess.run = lambda *a, **k: R(help_1204)
f1204 = mod._engine_flags("sd-cli")
mod.subprocess.run = lambda *a, **k: R("genesi-sd-cpp-cuda 1204-1\n")
build = mod._engine_build("genesi-sd-cpp-cuda")
mod.subprocess.run = lambda *a, **k: R("genesi-sd-cpp 2:929-3\n")
build_epoch = mod._engine_build("genesi-sd-cpp")
mod.subprocess.run = real_run
check("--high-noise-cfg-scale" in f929 and "--high-noise-cfg-scale" not in f1204 and "--tokenizer" in f1204,
      "the engine's flags are read from its --help", (f929, f1204))
check(build == 1204 and build_epoch == 929, "the engine's build is read from its package version",
      (build, build_epoch))
check(mod._engine_build("") == 0, "no package: build unknown (0), nothing is held back")

ENGINE["flags"] = f1204
check(not mod.engine_supports("--high-noise-cfg-scale") and mod.engine_supports("--tokenizer"),
      "engine_supports() answers from the engine's own list")
ENGINE["flags"] = []
check(mod.engine_supports("--high-noise-cfg-scale"),
      "an engine that could not be asked keeps the old behaviour")

print("== MOSS-Image needs engine 1204 ==")
moss, moss_edit = mod.model_by_id("moss-image"), mod.model_by_id("moss-image-edit")
check(moss and moss_edit, "MOSS-Image and MOSS-Image Edit are in the catalog")
for m in (moss, moss_edit):
    check(m.get("min_engine") == 1204, "%s declares the engine build it needs" % m["id"])
    parts = mod.variant_parts(m, m["variants"][0])
    check(parts.get("tokenizer") == "moss-tokenizer" and mod.PART_FLAGS["tokenizer"] == "--tokenizer",
          "%s hands the engine Qwen3.5's tokenizer.json (--tokenizer)" % m["id"], parts)
    check(parts.get("vae") == "flux2-vae", "%s reuses klein's FLUX.2 VAE (no second download)" % m["id"])
check("llm_vision" in mod.variant_parts(moss_edit, moss_edit["variants"][0])
      and "llm_vision" not in mod.variant_parts(moss, moss["variants"][0]),
      "only the editor brings the vision projector (it reads the picture)")

ENGINE["build"] = 929
check(mod.engine_too_old(moss) == 1204 and mod.model_state(moss)["engine_too_old"],
      "on engine 929 MOSS-Image is marked as needing a newer engine")
rc, ev = run(mod, "generate", "--model", "moss-image", "--prompt", "a cat")
check(rc == 2 and ev and ev[-1].get("code") == "engine-too-old" and "1204" in ev[-1].get("text", ""),
      "...and a run is refused at once, saying which build", ev[-1:])
check(not mod.engine_too_old(mod.model_by_id("z-image-turbo")),
      "a model with no minimum is never held back")
ENGINE["build"] = 1204
check(not mod.engine_too_old(moss) and not mod.model_state(moss)["engine_too_old"],
      "on engine 1204 MOSS-Image is allowed")
rc, ev = run(mod, "generate", "--model", "moss-image", "--prompt", "a cat")
check(ev and ev[-1].get("code") == "no-model", "...and goes on to the usual checks (not downloaded)", ev[-1:])
ENGINE["build"] = 0
check(not mod.engine_too_old(moss), "an engine whose build is unknown is not held back")

print("== MOSS-Image Edit's own LoRA ==")
v = moss_edit["variants"][0]
check("moss-edit-lora" in mod.variant_downloads(moss_edit, v),
      "the edit LoRA is downloaded with the editor")
check("moss-edit-lora" not in mod.variant_downloads(moss, moss["variants"][0]),
      "...and not with the generator")
# "Downloaded" without writing gigabytes: real-size files filled the disk once.
present = set(mod.variant_parts(moss_edit, v).values())
real_ready = mod.component_ready
mod.component_ready = lambda ref: ref in present
check(not mod.variant_ready(moss_edit, v), "without the LoRA the editor is not ready (MOSS ignores the picture)")
present.add("moss-edit-lora")
check(mod.variant_ready(moss_edit, v), "with it, it is")
s = mod.gen_settings(moss_edit, "edit", False)
check((mod.component_path("moss-edit-lora"), 1.0) in s["loras"], "the LoRA is always on, at weight 1.0", s["loras"])
check(not mod.gen_settings(moss, "generate", False)["loras"], "the generator gets no LoRA of its own")
check(mod.max_refs(moss_edit) >= 2, "the editor takes several pictures (the HQ workflow maps over them)")
argv = mod.build_cli_argv("sd-cli", moss_edit, v, s, "make it night", "o.png", 1024, 1024, 1,
                          "edit", "r.png", "cuda", False, False, 8192)
p = argv[argv.index("-p") + 1]
check("<lora:moss-edit-armV5:1>" in p and argv[argv.index("--tokenizer") + 1].endswith("moss-image-tokenizer.json"),
      "the engine gets the LoRA tag and the tokenizer", argv)
mod.component_ready = real_ready
used = sum(f.stat().st_size for f in tmp.rglob("*") if f.is_file())
check(used < 50 * 1024 * 1024, "this test wrote no model-sized files", used)


print("== Qwen-Image 2.1 ==")
q21 = mod.model_by_id("qwen-image-21")
check(q21 and set(q21["caps"]) >= {"generate", "edit"}, "Qwen-Image 2.1 generates and edits")
check(q21 and q21.get("min_engine") == 1204, "Qwen-Image 2.1 waits for engine 1204")
qp = mod.variant_parts(q21, q21["variants"][0])
check(qp.get("vae") == "qwen21-vae" and qp.get("vae") != "qwen-image-vae",
      "it brings its own VAE (the 2512 one does not fit it)", qp)
check(qp.get("llm") == "qwen3vl-8b-q4km" and qp.get("llm_vision") == "qwen3vl-8b-mmproj",
      "Qwen3-VL-8B plus the vision projector that reads the references", qp)
check("non-commercial" in q21["license"].lower() and "noncommercial" in q21["tags"],
      "its research licence is shown, not hidden", q21["license"])
editors = sorted((m for m in mod.MODELS if "edit" in m.get("caps", [])), key=lambda m: -m.get("identity", 0))
check(editors[0]["id"] == "qwen-image-21", "it heads the editors for keeping faces", [m["id"] for m in editors[:3]])
ENGINE["build"] = 929
check(mod.engine_too_old(q21) == 1204, "on engine 929 it is held back like MOSS")
ENGINE["build"] = 1204


def write_lora(path, keys):
    hdr = {k: {"dtype": "F16", "shape": [4, 3840], "data_offsets": [0, 2]} for k in keys}
    raw = json.dumps(hdr).encode()
    Path(path).write_bytes(struct.pack("<Q", len(raw)) + raw + b"\0\0")


print("== MOSS LoRAs ==")
f = tmp / "moss-lora.safetensors"
write_lora(f, ["layers.%d.proj.%s.lora_%s" % (i, p, ab) for i in range(2)
               for p in ("q", "k", "v", "o", "ffn_up_gate", "ffn_down") for ab in "AB"])
check(mod.detect_lora_family(str(f)) == "moss", "a MOSS LoRA (layers.N.proj.*) reads as MOSS-Image",
      mod.detect_lora_family(str(f)))
z = tmp / "z-lora.safetensors"
write_lora(z, ["diffusion_model.layers.0.attention.to_q.lora_A.weight"])
check(mod.detect_lora_family(str(z)) == "zimage", "a Z-Image LoRA is still Z-Image")
check(mod.LORA_FAMILIES.get("moss") == ["moss"], "MOSS-Image models take MOSS LoRAs")


def write_shaped(path, tensors):
    hdr = {k: {"dtype": "F16", "shape": s, "data_offsets": [0, 2]} for k, s in tensors.items()}
    raw = json.dumps(hdr).encode()
    Path(path).write_bytes(struct.pack("<Q", len(raw)) + raw + b"\0\0")


print("== Qwen-Image 2.1 LoRAs vs the 20B Qwen-Image ==")
# Shapes and names as read from real LoRAs on Hugging Face (2026-12).
def q21(prefix, a, b, mlp, blocks=32, w=4096, r=16):
    t = {}
    for i in range(blocks):
        for p in ("to_q", "to_k", "to_v", "to_out.0"):
            t["%stransformer_blocks.%d.attn.%s.%s" % (prefix, i, p, a)] = [r, w]
            t["%stransformer_blocks.%d.attn.%s.%s" % (prefix, i, p, b)] = [w, r]
        if mlp:
            t["%stransformer_blocks.%d.img_mlp.gate_up.%s" % (prefix, i, a)] = [r, w]
            t["%stransformer_blocks.%d.img_mlp.gate_up.%s" % (prefix, i, b)] = [24576, r]
            t["%stransformer_blocks.%d.img_mlp.out.%s" % (prefix, i, a)] = [r, 12288]
            t["%stransformer_blocks.%d.img_mlp.out.%s" % (prefix, i, b)] = [w, r]
    return t


cases = [
    ("ai-toolkit (diffusion_model., gate_up)", q21("diffusion_model.", "lora_A.weight", "lora_B.weight", True), "qwen21"),
    ("PEFT (bare, .default)", q21("", "lora_A.default.weight", "lora_B.default.weight", True), "qwen21"),
    ("Lightning (attention only)", q21("transformer.", "lora.down.weight", "lora.up.weight", False), "qwen21"),
]
z20 = q21("diffusion_model.", "lora_A.weight", "lora_B.weight", True, blocks=60, w=3072)
z20.update({"diffusion_model.transformer_blocks.0.img_mod.1.lora_A.weight": [16, 3072]})
cases.append(("the 20B Qwen-Image (60 x 3072)", z20, "qwen"))
klein = q21("transformer.", "lora_A.weight", "lora_B.weight", False, blocks=8)
klein.update({"transformer.single_transformer_blocks.0.attn.to_q.lora_A.weight": [16, 4096]})
cases.append(("FLUX.2 klein 9B (4096 wide, 8 blocks)", klein, "flux"))
for i, (what, tensors, want) in enumerate(cases):
    f = tmp / ("q21-%d.safetensors" % i)
    write_shaped(f, tensors)
    got = mod.detect_lora_family(str(f))
    check(got == want, "%s reads as %s" % (what, want), got)
check(mod.LORA_FAMILIES.get("qwen21") == ["qwen21"] and "qwen21" not in mod.LORA_FAMILIES["qwen"],
      "2.1 LoRAs go to Qwen-Image 2.1 only, and 20B ones never to it")

# A 2.1 LoRA imported before this fix was saved as "qwen": the list fixes it.
src = tmp / "q21-0.safetensors"
dst = Path(mod.models_dir()) / "userlora-old-q21.safetensors"
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_bytes(src.read_bytes())
mod.save_loras([{"id": "userlora-old-q21", "name": "old", "file": dst.name, "family": "qwen"}])
rc, ev = run(mod, "lora", "list")
check([x.get("family") for x in mod.load_loras()] == ["qwen21"],
      "a 2.1 LoRA already imported as Qwen-Image is looked at again", mod.load_loras())


def strip_comments(qml):
    out = []
    for line in qml.split("\n"):
        s = re.sub(r'"(?:[^"\\]|\\.)*"', lambda m: "S" * len(m.group(0)), line)
        i = s.find("//")
        out.append(line if i < 0 else line[:i])
    return "\n".join(out)


print("== the page ==")
page = strip_comments(PAGE.read_text(encoding="utf-8"))
can = page[page.find("function canRun()"):page.find("function run()")]
check("m.engine_too_old" in can, "the run button stays off for a model the engine is too old for")
check(page.count("engine_too_old") >= 3, "the page says why (run hint + model card)")
check('"moss": "MOSS-Image"' in page, "MOSS LoRAs are labelled in the LoRA list")
check('"qwen21": "Qwen-Image 2.1"' in page, "Qwen-Image 2.1 LoRAs are labelled as such, not as Qwen-Image")

print()
if failures:
    print("%d check(s) FAILED" % len(failures))
    sys.exit(1)
print("all checks passed")
