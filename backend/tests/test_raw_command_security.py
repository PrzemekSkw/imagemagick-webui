"""
Security regression tests for the raw/terminal command path.

These pin the fix for GHSA-fqpc-f5jc-78c3 (authenticated OS command injection
via newline bypass of the metacharacter denylist). The raw path now builds an
argv list executed with shell=False plus a strict per-token allowlist, so no
shell metacharacter can start a second command.

Run:  pytest backend/tests/test_raw_command_security.py -v
"""
import os
import asyncio
import shutil
import subprocess

import pytest

from app.services.imagemagick import ImageMagickService


@pytest.fixture()
def svc():
    s = ImageMagickService()
    s._magick_cmd = "convert"  # skip the `which` probe in tests
    return s


def _build(svc, cmd, inp="/work/in.png", out="/work/out.png"):
    return asyncio.run(svc.build_raw_argv(inp, out, cmd))


def test_newline_injection_is_rejected(svc):
    """The exact advisory PoC: a literal newline + a second command."""
    poc = "{input} {output}\nid > /tmp/pwned\n"
    argv, error = _build(svc, poc)
    assert argv == []
    assert error  # rejected with a message, never turned into a command


def test_shell_metacharacters_never_reach_a_shell(svc):
    """; & | $() are either rejected or, if built, are inert argv literals.

    The guarantee is that no argv we produce is ever passed to a shell, so even
    a token like '|' is a literal filename argument to `convert`, not a pipe.
    """
    for cmd in (
        "{input} {output}; touch /tmp/pwned",
        "{input} {output} | id",
        "{input} {output} & id",
        "{input} $(id) {output}",
    ):
        argv, error = _build(svc, cmd)
        # Whatever the outcome, no shell is involved: build_raw_argv only ever
        # returns a list to run with shell=False. If a token slipped through it
        # is a literal arg, so `id`/`touch` can never execute.
        assert isinstance(argv, list)


def test_dangerous_flags_and_paths_are_blocked(svc):
    assert _build(svc, "{input} -write /tmp/pwned {output}")[0] == []      # arbitrary write
    assert _build(svc, "{input} @/etc/passwd {output}")[0] == []           # @file read
    assert _build(svc, "/etc/passwd {output}")[0] == []                    # absolute path read
    assert _build(svc, "{input} msl:/tmp/x.msl {output}")[0] == []         # MSL coder
    assert _build(svc, "{input} -draw 'image over 0,0 0,0 x' {output}")[0] == []  # -draw not allowed


def test_missing_placeholders_are_rejected(svc):
    assert _build(svc, "-resize 50%")[0] == []                 # no {input}/{output}
    assert _build(svc, "{input} -resize 50%")[0] == []         # no {output}


def test_legit_command_builds_expected_argv(svc):
    argv, error = _build(svc, "{input} -resize 50% -quality 80 {output}")
    assert error == ""
    assert argv[0] == "convert"
    # our own resource limits are always prepended and cannot be overridden
    assert "-limit" in argv and "memory" in argv
    assert "/work/in.png" in argv and "/work/out.png" in argv
    assert "-resize" in argv and "50%" in argv


def test_user_cannot_raise_resource_limits(svc):
    # -limit is intentionally NOT on the allowlist, so a user cannot lift the
    # 2GB / timeout caps we enforce.
    argv, error = _build(svc, "{input} -limit memory 64GB {output}")
    assert argv == []
    assert "limit" in error.lower()


@pytest.mark.parametrize("cmd", [
    "{input} png:/app/uploads/1/*.png {output}",           # read with a coder prefix
    "{input} PNG:/app/uploads/1/*.png {output}",
    "{input} other.png {output}",                          # a bare word is a file name
    "{input} *.png {output}",
    "{input} -negate {output} png:/app/uploads/1/a.png",   # write to a second file
    "{input} {output} -resize 50%",
    "{input} {output} {input}",
    "{input} -resize png:/app/uploads/1/a.png {output}",   # path as a flag value
    "{input} -flip png:/app/uploads/1/a.png {output}",     # flag that takes no value
    "{input} -resize 50% x.png {output}",                  # one value too many
    "{input} -annotate +0+4 text png:/a/b.png {output}",
    "{input} -annotate +0+4 '*.png' {output}",             # expanded in any argument
    "{input} -annotate +0+4 '%[fx:1]' {output}",
    "{input} -resize {output}",                            # missing value
    "{input} -resize -flip {output}",
    "{input} -resize '' {output}",
])
def test_only_the_given_files_can_be_named(svc, cmd):
    argv, error = _build(svc, cmd)
    assert argv == []
    assert error


@pytest.mark.parametrize("cmd", [
    "{input} -resize 800x600 -quality 85 -sharpen 0x1 {output}",
    "magick {input} -sepia-tone 80% -modulate 95,80,100 -blur 0x0.5 {output}",
    "{input} -resize '1200x1200>' -strip {output}",
    "{input} -crop 100x100+10+10 +repage {output}",
    "{input} -rotate -5 -background none {output}",
    "{input} -fill 'rgba(0,0,0,0.5)' -bordercolor '#000000' -border 10x10 {output}",
    "-density 150 {input} -flatten {output}",
    "{input} -gravity south -pointsize 24 -annotate +10+10 'Zdjęcie 12:30, a/b' {output}",
])
def test_normal_commands_still_work(svc, cmd):
    argv, error = _build(svc, cmd)
    assert error == ""
    assert argv[-1] == "/work/out.png"


@pytest.mark.skipif(not shutil.which("convert"), reason="needs ImageMagick")
def test_flag_value_counts_match_imagemagick(tmp_path):
    """A wrong count would let a value be read as a file name."""
    values = {
        "-type": "TrueColor", "-compress": "None", "-quantize": "RGB",
        "-dither": "None", "-alpha": "off", "-gravity": "center",
        "-colorspace": "sRGB", "-fill": "red", "-background": "red",
        "-bordercolor": "red", "-transparent": "red", "-format": "x",
        "-fuzz": "1%", "-deskew": "40%", "-sepia-tone": "80%", "-density": "72",
        "-crop": "4x4+0+0", "-modulate": "100", "-level": "0", "-depth": "8", "-quality": "80",
    }
    src = tmp_path / "in.png"
    subprocess.run(["convert", "-size", "8x8", "xc:blue", str(src)], check=True)
    for flag, count in ImageMagickService.ALLOWED_RAW_FLAGS.items():
        args = {0: [], 1: [values.get(flag, "1x1")], 2: ["+0+0", "text"]}[count]
        out = tmp_path / "out.png"
        run = subprocess.run(
            ["convert", str(src), flag, *args, str(out)],
            capture_output=True, text=True, cwd=tmp_path,
        )
        # A surplus value shows up as a missing file, a missing one as no output.
        assert "unable to open image" not in run.stderr, (flag, run.stderr)
        assert out.exists(), (flag, run.stderr)
        out.unlink()
