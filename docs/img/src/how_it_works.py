"""Draw docs/img/how-it-works-{light,dark}.svg, the picture at the top of the README. No dependency.

  python3 docs/img/src/how_it_works.py docs/img

The idea it shows: what is outside your computer can be swapped (the AI agent, the source of your bank lines). On
your computer, bookbot tests every change, and only you let a change into your books, with a word that the agent
cannot type. Each area carries the badge of the idea it stands for: no AI lock-in, flexibility, local control.
"""

import sys
from pathlib import Path

THEMES = {
    "light": {"bg": "#ffffff", "edge": "#d1d9e0", "zone": "#f6f8fa", "zone_edge": "#afb8c1", "text": "#1f2328",
              "muted": "#59636e", "faint": "#818b98", "card": "#ffffff", "arrow": "#8c959f", "shadow": "#1f2328",
              "shadow_op": "0.10", "chip": "#ffffff", "key": "#ffffff", "key_edge": "#d4a72c",
              "blue": "#0969da", "blue_bg": "#ddf4ff", "gold": "#9a6700", "gold_bg": "#fff8c5", "gold_edge": "#d4a72c",
              "green": "#1a7f37", "green_bg": "#dafbe1", "purple": "#8250df", "purple_bg": "#fbefff"},
    "dark": {"bg": "#0d1117", "edge": "#3d444d", "zone": "#151b23", "zone_edge": "#656c76", "text": "#f0f6fc",
             "muted": "#9198a1", "faint": "#7d8590", "card": "#1c2128", "arrow": "#7d8590", "shadow": "#000000",
             "shadow_op": "0.5", "chip": "#0d1117", "key": "#1c2128", "key_edge": "#9e6a03",
             "blue": "#4493f8", "blue_bg": "#0d2b55", "gold": "#e3b341", "gold_bg": "#2e2309", "gold_edge": "#9e6a03",
             "green": "#3fb950", "green_bg": "#0d2a16", "purple": "#ab7df8", "purple_bg": "#2a1d47"},
}

W, H = 880, 318
CARD_Y, CARD_H, CARD_W = 74, 168, 150
CARDS = {"bookbot": 300, "you": 492, "books": 684}  # the x of each card
MID = CARD_Y + 50  # the line of the icons and of the arrows between the cards
CHAR = 6.55  # the width of a character of a badge (11.5px, semibold), about


def badge(x, y, label, color, bg):
    w = len(label) * CHAR + 18
    return (f'<rect x="{x}" y="{y - 13}" width="{w:.0f}" height="20" rx="10" fill="{bg}"/>'
            f'<text x="{x + 9}" y="{y + 1}" style="font-size:11.5px;font-weight:600;fill:{color}">{label}</text>')


def card(t, key, title, lines, icon, fill=None, edge=None):
    x = CARDS[key]
    cx = x + CARD_W / 2
    out = [f'<rect x="{x}" y="{CARD_Y}" width="{CARD_W}" height="{CARD_H}" rx="14" fill="{fill or t["card"]}" '
           f'stroke="{edge or t["edge"]}" filter="url(#sh)"/>',
           icon(t, cx, MID),
           f'<text class="h" x="{cx}" y="{CARD_Y + 110}" text-anchor="middle">{title}</text>']
    for i, line in enumerate(lines):
        out.append(f'<text class="s" x="{cx}" y="{CARD_Y + 133 + i * 17}" text-anchor="middle">{line}</text>')
    return "\n  ".join(out)


def shield(t, cx, cy):
    c = t["blue"]
    return (f'<circle cx="{cx}" cy="{cy}" r="27" fill="{t["blue_bg"]}"/>'
            f'<path class="i" stroke="{c}" d="M{cx},{cy - 15} l13,5 v10 c0,9 -6,15 -13,18 c-7,-3 -13,-9 -13,-18 v-10 z"/>'
            f'<path class="i" stroke="{c}" d="M{cx - 6},{cy} l4,4 l8,-9"/>')


def keycap(t, cx, cy):
    """The word that you type, as a key."""
    return (f'<rect x="{cx - 52}" y="{cy - 19}" width="104" height="40" rx="8" fill="{t["key_edge"]}"/>'
            f'<rect x="{cx - 52}" y="{cy - 21}" width="104" height="38" rx="8" fill="{t["key"]}" '
            f'stroke="{t["key_edge"]}" stroke-width="1.5"/>'
            f'<text x="{cx}" y="{cy + 3}" text-anchor="middle" style="font-family:ui-monospace,SFMono-Regular,Menlo,'
            f'monospace;font-size:14px;font-weight:700;letter-spacing:.08em;fill:{t["gold"]}">REFRESH</text>')


def ledger(t, cx, cy):
    c = t["green"]
    lx, ly = cx + 17, cy + 15  # the lock badge
    return (f'<circle cx="{cx}" cy="{cy}" r="27" fill="{t["green_bg"]}"/>'
            f'<path class="i" stroke="{c}" d="M{cx - 11},{cy - 15} h14 l8,8 v20 a2,2 0 0 1 -2,2 h-20 a2,2 0 0 1 -2,-2 '
            f'v-26 a2,2 0 0 1 2,-2 z"/>'
            f'<path class="i" stroke="{c}" d="M{cx - 7},{cy - 1} h12 M{cx - 7},{cy + 5} h12 M{cx - 7},{cy + 11} h7"/>'
            f'<circle cx="{lx}" cy="{ly}" r="11" fill="{t["card"]}" stroke="{t["green_bg"]}" stroke-width="2"/>'
            f'<rect x="{lx - 5}" y="{ly - 1}" width="10" height="8" rx="1.5" fill="{c}"/>'
            f'<path d="M{lx - 3},{ly - 1} v-2.5 a3,3 0 0 1 6,0 v2.5" fill="none" stroke="{c}" stroke-width="1.6"/>')


def chip(t, x, y, label, dashed=False):
    dash = ' stroke-dasharray="4 4"' if dashed else ""
    color = t["muted"] if dashed else t["text"]
    return (f'<rect x="{x}" y="{y}" width="200" height="30" rx="15" fill="{t["chip"]}" stroke="{t["edge"]}"{dash}/>'
            f'<text x="{x + 100}" y="{y + 19.5}" text-anchor="middle" style="font-size:12.5px;fill:{color}">{label}'
            f'</text>')


def svg(t):
    font = '-apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif'
    bx, ux, kx = CARDS["bookbot"], CARDS["you"], CARDS["books"]
    arrow = f'stroke="{t["arrow"]}" stroke-width="1.6" fill="none" marker-end="url(#ar)"'
    line = f'stroke="{t["arrow"]}" stroke-width="1.6" fill="none"'
    into = bx - 5  # where the arrows from outside end
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Outside your computer, the AI agent and the source of your bank lines can be swapped. On your computer, bookbot tests every change, and only you let a change into your books, by typing a word that the agent cannot type. Your books are plain text files in git, and closed years are locked.">
  <title>How bookbot works</title>
  <defs>
    <marker id="ar" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto">
      <path d="M1.5,1.5 L8.5,5 L1.5,8.5" fill="none" stroke="{t['arrow']}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>
    </marker>
    <filter id="sh" x="-20%" y="-20%" width="140%" height="150%">
      <feDropShadow dx="0" dy="2" stdDeviation="4" flood-color="{t['shadow']}" flood-opacity="{t['shadow_op']}"/>
    </filter>
    <style>
      text {{ font-family: {font}; }}
      .h {{ font-size: 15.5px; font-weight: 650; fill: {t['text']}; }}
      .s {{ font-size: 12.5px; fill: {t['muted']}; }}
      .z {{ font-size: 11px; font-weight: 700; letter-spacing: .09em; fill: {t['faint']}; }}
      .a {{ font-size: 11.5px; fill: {t['faint']}; }}
      .i {{ fill: none; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }}
    </style>
  </defs>
  <rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="14" fill="{t['bg']}" stroke="{t['edge']}"/>

  <!-- outside: what you can swap -->
  <text class="z" x="26" y="40">AI AGENTS</text>
  {badge(106, 40, "no lock-in", t["purple"], t["purple_bg"])}
  {chip(t, 26, 54, "Claude Code")}
  {chip(t, 26, 92, "another MCP client")}
  {chip(t, 26, 130, "or no agent at all", dashed=True)}
  <text class="z" x="26" y="196">BANK LINES</text>
  {badge(110, 196, "flexible", t["blue"], t["blue_bg"])}
  {chip(t, 26, 210, "CSV, OFX or app export")}
  {chip(t, 26, 248, "SimpleFIN bank feed")}

  <!-- your computer -->
  <rect x="250" y="16" width="614" height="286" rx="16" fill="{t['zone']}" stroke="{t['zone_edge']}" stroke-dasharray="5 5"/>
  <text class="z" x="272" y="45">YOUR COMPUTER</text>
  {badge(392, 45, "local control", t["green"], t["green_bg"])}
  <text class="a" x="505" y="45">Mac or Linux. Your files stay here.</text>

  <path d="M228,69 C 258,69 262,{MID - 6} {into - 14},{MID - 6}" {line}/>
  <path d="M228,107 C 254,107 262,{MID - 6} {into - 14},{MID - 6}" {line}/>
  <path d="M{into - 15},{MID - 6} H {into}" {arrow}/>
  <path d="M228,225 C 262,225 262,{MID + 44} {into - 14},{MID + 44}" {line}/>
  <path d="M228,263 C 266,263 262,{MID + 44} {into - 14},{MID + 44}" {line}/>
  <path d="M{into - 15},{MID + 44} H {into}" {arrow}/>

  {card(t, "bookbot", "bookbot", ["tests every change;", "rules first, no AI inside"], shield)}
  {card(t, "you", "You decide", ["read the test run,", "then type the word"], keycap,
        fill=t["gold_bg"], edge=t["gold_edge"])}
  {card(t, "books", "Your books", ["plain text files in git;", "closed years locked"], ledger)}

  <path d="M{bx + CARD_W + 4},{MID} H {ux - 6}" {arrow}/>
  <path d="M{ux + CARD_W + 4},{MID} H {kx - 6}" {arrow}/>
  <text class="a" x="{(bx + CARD_W + ux) / 2}" y="{MID - 9}" text-anchor="middle">asks</text>
  <text class="a" x="{(ux + CARD_W + kx) / 2}" y="{MID - 9}" text-anchor="middle">writes</text>

  <text x="{(bx + kx + CARD_W) / 2}" y="{CARD_Y + CARD_H + 36}" text-anchor="middle" style="font-size:14px;fill:{t['muted']}">The agent proposes. <tspan style="font-weight:650;fill:{t['text']}">Only you approve.</tspan></text>
</svg>
"""


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    for name, theme in THEMES.items():
        (out / f"how-it-works-{name}.svg").write_text(svg(theme), encoding="utf-8")
