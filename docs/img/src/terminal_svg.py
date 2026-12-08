"""Make an animated terminal SVG for the README from a transcript. No dependency: python3 terminal_svg.py IN OUT.

The transcript is text. A line that starts with "$ " is a command: it is typed. Any other line is output: it shows at
once. A line "@pause 2.5" waits. A line "@clear" clears the screen. Text after "  # " on a command line is a comment
(dim). Output lines can start with a style tag: "[ok]", "[bad]", "[dim]", "[warn]".

The output of each command in docs/img/src/*.txt is real: it was copied from a run on the demo book (bookbot init
--demo) and shortened with "…" where the JSON is long. Run the commands again when the output changes.

The SVG uses SMIL (<animate>), so it plays in an <img> on GitHub, and loops.
"""

import html
import sys

W, PAD, LH, FS, CW = 880, 18, 19, 13.2, 7.95  # width, padding, line height, font size, char width
TYPE_CPS, AFTER_CMD, AFTER_OUT, HOLD = 38.0, 0.45, 0.12, 4.0
COLORS = {"": "#d8dee9", "ok": "#a3d977", "bad": "#ff7b72", "dim": "#8b949e", "warn": "#e3b341", "cmd": "#e6edf3",
          "prompt": "#79c0ff", "comment": "#8b949e"}


def parse(text):
    screens, cur, t = [], [], 0.6
    for raw in text.splitlines():
        if raw.startswith("@pause"):
            t += float(raw.split()[1])
            continue
        if raw.strip() == "@clear":
            screens.append((cur, t))
            cur, t = [], t + 0.0
            continue
        if raw.startswith("$ "):
            cmd, _, comment = raw[2:].partition("  # ")
            dur = len(cmd) / TYPE_CPS
            cur.append({"kind": "cmd", "text": cmd, "comment": comment, "start": t, "end": t + dur})
            t += dur + AFTER_CMD
        else:
            style, body = "", raw
            for tag in ("ok", "bad", "dim", "warn"):
                if raw.startswith(f"[{tag}]"):
                    style, body = tag, raw[len(tag) + 2:]
            cur.append({"kind": "out", "text": body, "style": style, "start": t, "end": t})
            t += AFTER_OUT
    screens.append((cur, t))
    return screens, t + HOLD


def esc(text):
    """Escape for XML. Spaces become no-break spaces: an <img> SVG collapses runs of spaces."""
    return html.escape(text).replace(" ", "\u00a0")


def kt(x, total):
    return f"{min(max(x / total, 0.0), 1.0):.5f}"


def render(text, title):
    screens, total = parse(text)
    rows = max(len(s) for s, _ in screens)
    h = PAD * 2 + 30 + rows * LH
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{h}" viewBox="0 0 {W} {h}" role="img" '
           f'aria-label="{html.escape(title)}">',
           f'<title>{html.escape(title)}</title>',
           f'<rect width="{W}" height="{h}" rx="10" fill="#0d1117"/>',
           f'<rect width="{W}" height="28" rx="10" fill="#161b22"/><rect y="18" width="{W}" height="10" fill="#161b22"/>',
           *(f'<circle cx="{18 + i * 18}" cy="14" r="5.5" fill="{c}"/>' for i, c in
             enumerate(("#ff5f57", "#febc2e", "#28c840"))),
           f'<text x="{W / 2}" y="18.5" fill="#8b949e" font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" '
           f'font-size="12" text-anchor="middle">{html.escape(title)}</text>',
           f'<g font-family="ui-monospace,SFMono-Regular,Menlo,Consolas,monospace" font-size="{FS}" '
           f'xml:space="preserve" style="white-space:pre">']
    for si, (lines, end) in enumerate(screens):
        last = si == len(screens) - 1
        stop = total if last else end
        for i, ln in enumerate(lines):
            y = PAD + 30 + (i + 1) * LH - 5
            s, e = ln["start"], ln["end"]
            vis = (f'<animate attributeName="opacity" dur="{total:.2f}s" repeatCount="indefinite" calcMode="discrete" '
                   f'keyTimes="0;{kt(s, total)};{kt(stop, total)}" values="0;1;0"/>')
            if ln["kind"] == "cmd":
                txt = esc(ln["text"])
                width = (len(ln["text"]) + 2) * CW
                cid = f"c{si}_{i}"
                out.append(f'<clipPath id="{cid}"><rect x="{PAD}" y="{y - LH + 5}" height="{LH}" width="0">'
                           f'<animate attributeName="width" dur="{total:.2f}s" repeatCount="indefinite" '
                           f'keyTimes="0;{kt(s, total)};{kt(e, total)};1" values="0;0;{width:.1f};{width:.1f}"/>'
                           f'</rect></clipPath>')
                out.append(f'<g opacity="0">{vis}<text x="{PAD}" y="{y}"><tspan fill="{COLORS["prompt"]}">$ </tspan>'
                           f'<tspan fill="{COLORS["cmd"]}" clip-path="url(#{cid})">{txt}</tspan></text>')
                if ln["comment"]:
                    cx = PAD + width + CW
                    out.append(f'<text x="{cx:.1f}" y="{y}" fill="{COLORS["comment"]}" opacity="0">'
                               f'<animate attributeName="opacity" dur="{total:.2f}s" repeatCount="indefinite" '
                               f'calcMode="discrete" keyTimes="0;{kt(e, total)};{kt(stop, total)}" values="0;1;0"/>'
                               f'# {esc(ln["comment"])}</text>')
                out.append("</g>")
            else:
                out.append(f'<text x="{PAD}" y="{y}" fill="{COLORS[ln["style"]]}" opacity="0">{vis}'
                           f'{esc(ln["text"])}</text>')
    out.append("</g></svg>")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    src, dst = sys.argv[1], sys.argv[2]
    text = open(src, encoding="utf-8").read()
    title, _, body = text.partition("\n")
    open(dst, "w", encoding="utf-8").write(render(body, title.removeprefix("title: ")))
