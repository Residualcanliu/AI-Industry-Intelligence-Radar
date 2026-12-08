"""把事件卡渲染成一个可直接双击打开的 HTML 预览页。

为什么把数据内嵌进 HTML，而不是让它 fetch sample_events.json：
浏览器对 file:// 下的 fetch 有跨域限制，双击打开会白屏。
所以这里做"生成静态页"——数据变了重跑一次脚本即可。

    python scripts/render_preview.py
    python scripts/render_preview.py --out frontend/preview.html
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app import official, sites  # noqa: E402

TPL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI Radar · 事件预览</title>
<style>
  :root {
    --bg: #ffffff; --fg: #1a1a1a; --muted: #6b6b6b; --line: #e6e6e6;
    --card: #ffffff; --soft: #f6f6f6; --warn-bg: #fff8e6; --warn-line: #e8c56a;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #161616; --fg: #ededed; --muted: #9a9a9a; --line: #2e2e2e;
      --card: #1d1d1d; --soft: #242424; --warn-bg: #2a2416; --warn-line: #6b5a2a;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 40px 24px 80px; background: var(--bg); color: var(--fg);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
                 "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
    font-size: 14px; line-height: 1.65;
    -webkit-font-smoothing: antialiased;
  }
  .wrap { max-width: 820px; margin: 0 auto; }
  .top { display: flex; align-items: baseline; gap: 12px; margin-bottom: 6px; }
  .dot { width: 9px; height: 9px; border-radius: 2px; background: #3b6fe0; display: inline-block; }
  h1 { font-size: 17px; font-weight: 500; margin: 0; letter-spacing: .2px; }
  .sub { color: var(--muted); font-size: 12.5px; margin: 0 0 28px; }
  .ev {
    border: 1px solid var(--line); border-radius: 10px; background: var(--card);
    margin-bottom: 14px; overflow: hidden;
  }
  .hd { padding: 16px 18px; cursor: pointer; display: flex; gap: 14px; align-items: flex-start; }
  .hd:hover { background: var(--soft); }
  .imp {
    flex: 0 0 auto; font-size: 11.5px; padding: 2px 7px; border-radius: 4px;
    min-width: 52px; text-align: center; font-variant-numeric: tabular-nums;
    font-weight: 500; line-height: 1.5;
  }
  /* 重要度色阶：只用蓝灰，不用红绿——红绿在中文语境是涨跌，会读成好坏 */
  .imp-5 { background: #16336e; color: #ffffff; }
  .imp-4 { background: #2a5596; color: #ffffff; }
  .imp-3 { background: #557fbe; color: #ffffff; }
  .imp-2 { background: #9bafc9; color: #1a1a1a; }
  .imp-1 { background: #cfd7e2; color: #1a1a1a; }
  @media (prefers-color-scheme: dark) {
    .imp-5 { background: #2f5fa8; color: #ffffff; }
    .imp-4 { background: #3a6fbd; color: #ffffff; }
    .imp-3 { background: #4a7fc9; color: #ffffff; }
    .imp-2 { background: #46586f; color: #ededed; }
    .imp-1 { background: #3a4553; color: #ededed; }
  }
  .tag {
    display: inline-block; font-size: 11px; padding: 1px 5px; border-radius: 3px;
    border: 1px solid var(--line); color: var(--muted); margin-left: 6px;
    vertical-align: 1px;
  }
  .tag-official { border-color: #7ba4d9; color: #4a76b8; }
  @media (prefers-color-scheme: dark) {
    .tag-official { border-color: #4a76b8; color: #8fb4e0; }
  }
  .tl-item.is-latest {
    background: rgba(90, 140, 210, 0.08); border-radius: 5px;
    padding: 4px 6px; margin-left: -6px;
  }
  .hd-main { flex: 1 1 auto; min-width: 0; }
  .title { font-size: 15px; font-weight: 500; margin: 0 0 4px; line-height: 1.45; }
  .meta { font-size: 12px; color: var(--muted); display: flex; gap: 10px; flex-wrap: wrap; }
  .caret { color: var(--muted); font-size: 12px; padding-top: 3px; }
  .bd { display: none; padding: 0 18px 18px 18px; border-top: 1px solid var(--line); }
  .ev.open .bd { display: block; }
  .ev.open .hd { background: var(--soft); }
  .sum {
    margin: 16px 0 0; padding: 12px 14px; background: var(--soft);
    border-radius: 8px; font-size: 14px;
  }
  .lbl {
    font-size: 12px; color: var(--muted); margin: 20px 0 8px;
    letter-spacing: .3px;
  }
  .tl { border-left: 1px solid var(--line); padding-left: 14px; margin-left: 3px; }
  .tl-item { margin-bottom: 10px; }
  .tl-ts { font-size: 12px; color: var(--muted); margin-right: 8px; font-variant-numeric: tabular-nums; }
  .tl-src { font-size: 12px; color: var(--muted); }
  .tl-item:last-child { margin-bottom: 0; }
  .src { margin-bottom: 8px; }
  .src-site { font-size: 12px; color: var(--muted); }
  .src-title { font-size: 13.5px; }
  .src a { color: inherit; text-decoration: none; border-bottom: 1px solid var(--line); }
  .src a:hover { border-bottom-color: var(--muted); }
  .dis { border: 1px solid var(--warn-line); background: var(--warn-bg); border-radius: 8px; padding: 12px 14px; margin-bottom: 10px; }
  .dis-claim { font-size: 13px; font-weight: 500; margin: 0 0 8px; }
  .side { margin: 0 0 8px; font-size: 13px; }
  .side:last-child { margin-bottom: 0; }
  .side-site { font-size: 12px; color: var(--muted); display: block; }
  .quote { color: var(--fg); }
  .unstated { color: var(--muted); font-style: normal; }
  .dis-note { font-size: 12.5px; color: var(--muted); margin: 8px 0 0; padding-top: 8px; border-top: 1px dashed var(--warn-line); }
  .empty { font-size: 13px; color: var(--muted); }
  .foot { margin-top: 32px; font-size: 12px; color: var(--muted); }
</style>
</head>
<body>
<div class="wrap">
  <div class="top"><span class="dot"></span><h1>AI Radar · 事件预览</h1></div>
  <p class="sub">__SUB__</p>
  <div id="list"></div>
  <p class="foot">点击标题展开详情 · 数据来自 data/sample_events.json · 生成于 __GEN__</p>
</div>
<script>
const DATA = __DATA__;

function fmt(ts) {
  if (!ts) return "时间未知";
  const d = new Date(ts);
  if (isNaN(d)) return ts;
  const p = n => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}/${d.getDate()} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function renderTimeline(t) {
  if (!t || !t.length) return '<p class="empty">无</p>';
  // 数据已按最近在前排好，第一条加底色，让"最新进展"一眼可见
  return '<div class="tl">' + t.map((n, i) =>
    `<div class="tl-item${i === 0 ? " is-latest" : ""}">` +
    `<span class="tl-ts">${esc(fmt(n.ts))}</span>${esc(n.text)}` +
    (n.source ? ` <span class="tl-src">· ${esc(n.source)}</span>` : "") +
    (i === 0 ? '<span class="tag">最新</span>' : "") + `</div>`
  ).join("") + "</div>";
}

function renderSources(s) {
  if (!s || !s.length) return '<p class="empty">无</p>';
  return s.map(x =>
    `<div class="src"><span class="src-site">${esc(x.site)} · ${esc(fmt(x.published_at))}</span>` +
    (x.is_official ? '<span class="tag tag-official">官方</span>' : "") + `<br>` +
    `<span class="src-title"><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a></span></div>`
  ).join("");
}

function renderDis(d) {
  if (!d || !d.length) return '<p class="empty">各方说法一致，无分歧</p>';
  return d.map(g => {
    const sides = g.sides.map(s => {
      const body = s.quote
        ? `<span class="quote">“${esc(s.quote)}”</span>`
        : `<span class="unstated">未作说明</span>`;
      const name = s.url
        ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.source)}</a>`
        : esc(s.source);
      return `<p class="side"><span class="side-site">${name}</span>${body}</p>`;
    }).join("");
    return `<div class="dis"><p class="dis-claim">${esc(g.claim)}</p>${sides}` +
           (g.note ? `<p class="dis-note">${esc(g.note)}</p>` : "") + `</div>`;
  }).join("");
}

document.getElementById("list").innerHTML = DATA.map((c, i) => `
  <div class="ev${i === 0 ? " open" : ""}" data-i="${i}">
    <div class="hd">
      <div class="imp imp-${c.importance}">重要度 ${c.importance}</div>
      <div class="hd-main">
        <p class="title">${esc(c.title)}</p>
        <div class="meta">
          <span>${c.source_count} 家来源</span>
          <span>${esc(fmt(c.last_seen_ts || c.last_updated))}</span>
          ${c.thread_key ? `<span>线索 ${esc(c.thread_key)}</span>` : ""}
        </div>
      </div>
      <div class="caret">${i === 0 ? "收起" : "展开"}</div>
    </div>
    <div class="bd">
      <p class="lbl">概括</p>
      <p class="sum">${esc(c.summary)}</p>
      <p class="lbl">重要性</p>
      <p style="margin:0;font-size:13.5px">${esc(c.why_it_matters)}</p>
      <p class="lbl">事件时间线 · ${c.timeline.length} 个节点</p>
      ${renderTimeline(c.timeline)}
      <p class="lbl">多源对照 · ${c.sources.length} 篇</p>
      ${renderSources(c.sources)}
      <p class="lbl">分歧 · ${c.disagreements.length} 处</p>
      ${renderDis(c.disagreements)}
    </div>
  </div>
`).join("");

document.querySelectorAll(".ev .hd").forEach(hd => {
  hd.addEventListener("click", () => {
    const ev = hd.parentElement;
    ev.classList.toggle("open");
    hd.querySelector(".caret").textContent = ev.classList.contains("open") ? "收起" : "展开";
  });
});
</script>
</body>
</html>
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(BASE / "data" / "sample_events.json"))
    ap.add_argument("--out", default=str(BASE / "preview.html"))
    args = ap.parse_args()

    data = json.loads(Path(args.src).read_text(encoding="utf-8"))

    # 标出官方来源：渲染层需要一个布尔值，不想让前端自己去维护域名表
    official_domains = [d for ds in official.OFFICIAL.values() for d in ds]
    for card in data:
        for s in card.get("sources", []):
            host = sites.host_of(s.get("url", ""))
            s["is_official"] = any(
                host == d or host.endswith("." + d) for d in official_domains
            )
    total_sources = sum(len(c["sources"]) for c in data)
    site_names = {s["site"] for c in data for s in c["sources"]}
    dis = sum(len(c["disagreements"]) for c in data)
    nodes = sum(len(c["timeline"]) for c in data)

    sub = (
        f"{len(data)} 个事件 · {total_sources} 篇来源（{len(site_names)} 个站点） · "
        f"{nodes} 个时间线节点 · {dis} 处分歧"
    )
    html = (
        TPL.replace("__DATA__", json.dumps(data, ensure_ascii=False))
        .replace("__SUB__", sub)
        .replace("__GEN__", datetime.now().strftime("%Y-%m-%d %H:%M"))
    )

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print(f"已生成 {out}（{len(html) / 1024:.1f} KB）")
    print(sub)


if __name__ == "__main__":
    main()
