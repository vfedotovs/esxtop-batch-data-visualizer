"""Interactive, self-contained HTML report (#75).

``esxtop-viz all --html`` (or ``esxtop-viz html``) writes ``report.html`` into
the per-run directory (layout: :mod:`report`). It opens from disk with no
server, in any browser, and complements the PNG/SVG charts and ``index.md``:

* **By category** - every counter of the run (VMDK categories, then physical
  disk devices), each with a MIN/AVG/MAX table of *every* instance beside an
  interactive chart (zoom, pan, hover, legend toggles). Ticking rows in the
  table adds or removes lines; the highest-average ``--lines`` start selected.
* **By VM / device** - a tree VM -> VMDK -> every category of that instance,
  so one VM's disks can be read together.

The page is built client-side from one JSON block, so the DOM stays small even
for hundreds of categories (charts are drawn when opened, not at load).

Size control
------------
Plotly itself is one ~4.8 MB bundle, inlined once (or loaded from the CDN with
``--html-cdn``). Series are kept for the ``top`` highest-average instances of
each category only (``--top``; the table still lists all of them), and a series
longer than ``--html-points`` samples is reduced to a min/max envelope: the
capture is cut into ``points / 2`` equal buckets and each bucket keeps its
minimum and maximum (in time order), so latency spikes are never smoothed
away. The report says so in its header; the MIN/AVG/MAX figures always come
from the full data.

Plotly is the optional ``html`` extra (``pip install esxtop-visualizer[html]``);
only its bundled plotly.js is used, so nothing is rendered server-side.
"""

import html
import json
import math
import os
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Sequence, Tuple

from . import report as layout

#: Written at the root of the run directory, linked from ``index.md``.
REPORT_NAME = "report.html"

#: Default samples kept per plotted series (an envelope has two per bucket).
DEFAULT_POINTS = 400

MIN_POINTS = 4

INSTALL_HINT = ("the HTML report needs plotly; install it with "
                "'pip install esxtop-visualizer[html]' (or 'pip install plotly')")


class HtmlReportError(RuntimeError):
    """The HTML report cannot be produced (plotly missing, bad option)."""


@dataclass
class HtmlOptions:
    """What ``--html`` was asked for."""

    points: int = DEFAULT_POINTS
    cdn: bool = False
    top: int = layout.DEFAULT_TOP
    lines: int = 10
    path: str = REPORT_NAME

    def __post_init__(self) -> None:
        if self.points < MIN_POINTS:
            raise HtmlReportError(f"--html-points must be at least {MIN_POINTS}, "
                                  f"not {self.points}")


def plotly_bundle(cdn: bool = False) -> str:
    """The ``<script>`` that provides ``Plotly``; raises if plotly is not installed."""
    try:
        from plotly.offline import get_plotlyjs, get_plotlyjs_version
    except ImportError as error:
        raise HtmlReportError(INSTALL_HINT) from error
    if cdn:
        return ('<script src="https://cdn.plot.ly/plotly-%s.min.js" charset="utf-8">'
                "</script>" % get_plotlyjs_version())
    # A literal "</script" inside the bundle would end the element early.
    return '<script charset="utf-8">%s</script>' % get_plotlyjs().replace("</script", "<\\/script")


def require_plotly() -> None:
    """Fail clearly, before any work is done, when plotly is missing."""
    try:
        import plotly  # noqa: F401
    except ImportError as error:
        raise HtmlReportError(INSTALL_HINT) from error


def envelope(values: Sequence[float], points: int) -> Tuple[List[Optional[float]], bool]:
    """``values`` reduced to at most ``points`` samples; ``(samples, reduced)``.

    Short series are returned as they are (NaN becomes ``None``). Longer ones
    become a min/max envelope of ``points // 2`` buckets, two samples each, in
    the order they occurred; a bucket without a number gives two ``None``.
    """
    count = len(values)
    if count <= points:
        return [_clean(v) for v in values], False
    buckets = points // 2
    out: List[Optional[float]] = []
    for bucket in range(buckets):
        start, stop = bucket * count // buckets, (bucket + 1) * count // buckets
        segment = [v for v in values[start:stop] if v == v and not math.isinf(v)]
        if not segment:
            out += [None, None]
            continue
        low, high = min(segment), max(segment)
        first, second = (low, high) if segment.index(low) <= segment.index(high) else (high, low)
        out += [_clean(first), _clean(second)]
    return out, True


def bucket_times(timeline: Sequence[datetime], points: int) -> List[str]:
    """One timestamp per envelope bucket (its middle sample)."""
    count, buckets = len(timeline), points // 2
    return [_stamp(timeline[min(count - 1, ((b * count // buckets)
                                            + ((b + 1) * count // buckets)) // 2)])
            for b in range(buckets)]


def _stamp(moment) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S") if hasattr(moment, "strftime") else str(moment)


def _clean(value) -> Optional[float]:
    if value is None or value != value or math.isinf(value):
        return None
    value = round(float(value), 4)
    return int(value) if value == int(value) else value


def _number(value: Optional[float]) -> Optional[float]:
    return None if value is None else _clean(value)


class HtmlReport:
    """Collects categories (from the full run's loop) and writes ``report.html``."""

    def __init__(self, capture: str, options: Optional[HtmlOptions] = None) -> None:
        require_plotly()
        self.capture = capture
        self.options = options or HtmlOptions()
        self.categories: List[dict] = []
        self.timelines: List[dict] = []
        self._timeline_ids: Dict[tuple, int] = {}
        self.series_total = 0
        self.reduced = 0

    def add_category(self, category: str, kind: str, rows, timeline, series_by_column) -> None:
        """Add one counter.

        ``rows`` are the instances' :class:`describe.LatencyRow` (every one, any
        order); only the ``top`` highest-average ones keep a series, taken from
        ``series_by_column``. ``timeline`` is the shared sample times.
        """
        from .visualizer import y_axis_label

        options = self.options
        drawable = sorted((r for r in rows if r.average is not None),
                          key=lambda r: r.average, reverse=True)
        if not drawable:
            return
        keep = len(drawable) if not options.top else options.top
        initial = len(drawable) if not options.lines else options.lines
        tl_key = (len(timeline), _stamp(timeline[0]), _stamp(timeline[-1]))
        if tl_key not in self._timeline_ids:
            reduced = len(timeline) > self.options.points
            self._timeline_ids[tl_key] = len(self.timelines)
            self.timelines.append({
                "x": (bucket_times(timeline, self.options.points) if reduced
                      else [_stamp(t) for t in timeline]),
                "envelope": reduced, "samples": len(timeline)})
        table = []
        for position, row in enumerate(drawable):
            y = None
            if position < max(keep, min(initial, len(drawable))):
                y, was_reduced = envelope(series_by_column[row.column].values(),
                                          self.options.points)
                self.series_total += 1
                self.reduced += was_reduced
            table.append([row.name, _number(row.minimum), _number(row.average),
                          _number(row.maximum), row.samples, y])
        self.categories.append({
            "name": category, "kind": kind, "ylabel": y_axis_label(counter=category),
            "timeline": self._timeline_ids[tl_key], "initial": min(initial, len(drawable)),
            "nodata": len(rows) - len(drawable), "rows": table})

    def document(self) -> str:
        options = self.options
        data = {
            "capture": os.path.basename(self.capture),
            "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "points": options.points, "top": options.top, "lines": options.lines,
            "reduced": self.reduced, "series": self.series_total,
            "timelines": self.timelines, "categories": self.categories,
            "devices_dir": layout.DEVICES_DIR,
        }
        payload = json.dumps(data, separators=(",", ":"), ensure_ascii=False,
                             allow_nan=False).replace("</", "<\\/")
        pieces = {"TITLE": html.escape(os.path.basename(self.capture)),
                  "PLOTLY": plotly_bundle(options.cdn), "DATA": payload}
        # One pass, so a capture named "@@DATA@@" cannot be substituted twice.
        return re.sub(r"@@(TITLE|PLOTLY|DATA)@@", lambda m: pieces[m.group(1)], _TEMPLATE)

    def write(self, run_dir: str) -> str:
        """Write ``report.html`` into ``run_dir`` (atomically); return its relative path."""
        os.makedirs(run_dir, exist_ok=True)
        target = os.path.join(run_dir, self.options.path)
        temp = target + ".part"
        try:
            with open(temp, "w", encoding="utf-8") as handle:
                handle.write(self.document())
            os.replace(temp, target)
        finally:
            if os.path.exists(temp):
                os.remove(temp)
        return self.options.path


_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>esxtop report - @@TITLE@@</title>
<style>
:root{--bg:#fff;--fg:#1d2733;--mut:#667;--line:#dde3ea;--acc:#1f6feb;--side:#f5f7fa}
*{box-sizing:border-box}
body{margin:0;font:14px/1.4 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--fg);background:var(--bg);display:flex;flex-direction:column;height:100vh}
header{padding:10px 16px;border-bottom:1px solid var(--line)}
header h1{margin:0;font-size:17px}
header p{margin:2px 0 0;color:var(--mut);font-size:12px}
#layout{flex:1;display:flex;min-height:0}
nav{width:300px;min-width:220px;background:var(--side);border-right:1px solid var(--line);display:flex;flex-direction:column}
nav .tabs{display:flex}
nav .tabs button{flex:1;border:0;border-bottom:2px solid transparent;background:none;padding:8px;cursor:pointer;font:inherit}
nav .tabs button.on{border-color:var(--acc);font-weight:600}
nav input{margin:8px;padding:5px 8px;border:1px solid var(--line);border-radius:4px;font:inherit}
#tree{flex:1;overflow:auto;padding:0 8px 12px}
#tree h3{font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--mut);margin:12px 4px 4px}
#tree a{display:block;padding:3px 6px;border-radius:4px;color:inherit;text-decoration:none;cursor:pointer;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#tree a:hover{background:#e6ecf3}
#tree a.on{background:var(--acc);color:#fff}
#tree a.on .n{color:#dbe8ff}
#tree details{margin-left:2px}
#tree summary{cursor:pointer;padding:3px 4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#tree details details{margin-left:12px}
#tree .n{color:var(--mut);font-size:11px;margin-left:4px}
main{flex:1;overflow:auto;padding:14px 18px;min-width:0}
main h2{margin:0 0 2px;font-size:18px}
.sub{color:var(--mut);margin:0 0 10px;font-size:12px}
.plot{width:100%;height:430px;border:1px solid var(--line);border-radius:6px;margin:10px 0}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:3px 8px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
table.cat th:nth-child(2),table.cat td:nth-child(2),table.inst th:first-child,table.inst td:first-child{text-align:left;white-space:normal;word-break:break-all}
th{cursor:pointer;position:sticky;top:0;background:var(--bg)}
tr.off td{color:var(--mut)}
tr:hover td{background:#f0f4f9}
.tablewrap{max-height:300px;overflow:auto;border:1px solid var(--line);border-radius:6px}
.tools{display:flex;gap:8px;align-items:center;margin:8px 0;flex-wrap:wrap}
.tools input{padding:4px 8px;border:1px solid var(--line);border-radius:4px}
.tools button{padding:4px 10px;border:1px solid var(--line);background:var(--side);border-radius:4px;cursor:pointer}
.note{color:var(--mut);font-size:12px}
.empty{color:var(--mut);padding:30px}
</style>
</head>
<body>
<header>
<h1>esxtop report: <span id="cap"></span></h1>
<p id="meta"></p>
</header>
<div id="layout">
<nav>
<div class="tabs"><button id="tab-cat" class="on">By category</button><button id="tab-inst">By VM / device</button></div>
<input id="filter" type="search" placeholder="Filter...">
<div id="tree"></div>
</nav>
<main id="main"><p class="empty">Pick a category or an instance on the left.</p></main>
</div>
@@PLOTLY@@
<script id="report-data" type="application/json">@@DATA@@</script>
<script>
(function(){
"use strict";
var D=JSON.parse(document.getElementById("report-data").textContent);
var $=function(id){return document.getElementById(id)};
var el=function(tag,props,kids){var e=document.createElement(tag);
  for(var k in (props||{})){if(k==="text")e.textContent=props[k];else if(k==="cls")e.className=props[k];else e[k]=props[k];}
  (kids||[]).forEach(function(c){e.appendChild(c)});return e;};
var mode="cat", current=null, lazy=null;
var PAGE=200;

$("cap").textContent=D.capture;
var cats=D.categories, nSeries=D.series;
(function(){
  var parts=[cats.length+" categories", nSeries+" plotted series (highest average "+(D.top?"top "+D.top+" per category":"all instances")+")", "generated "+D.generated];
  var p=$("meta"); p.textContent=parts.join(" \u00b7 ")+". ";
  var note=D.reduced?"Charts of "+D.reduced+" long series show a min/max envelope (at most "+D.points+" points each, so spikes are kept); the table figures use every sample.":"All samples are plotted (series have at most "+D.points+" points).";
  p.appendChild(document.createTextNode(note));
})();

function fmt(v){return v===null||v===undefined?"n/a":v.toFixed(4)}
function xs(c){var t=D.timelines[c.timeline];
  if(!t.envelope)return t.x;
  if(!t._x){t._x=[];t.x.forEach(function(s){t._x.push(s,s)})}
  return t._x;}
function split(name){var m=/^(.*):(scsi\d+:\d+)$/.exec(name);return m?[m[1],m[2]]:[name,null]}
function isDevice(c){return c.kind==="device"}

function trace(c,row){return {x:xs(c),y:row[5],name:row[0],type:"scatter",mode:"lines",connectgaps:false,
  line:{width:1.4},hovertemplate:"%{x}<br>%{y}<extra>"+row[0]+"</extra>"}}
function layout(c,title){return {title:{text:title,font:{size:14}},margin:{l:60,r:20,t:40,b:50},
  xaxis:{title:"Timestamp",type:"date"},yaxis:{title:c.ylabel,rangemode:"tozero"},
  hovermode:"closest",legend:{orientation:"h",y:-0.25}}}
function draw(div,c,rows,title){
  Plotly.react(div,rows.map(function(r){return trace(c,r)}),layout(c,title),{responsive:true,displaylogo:false,showSendToCloud:false});
}
function lazyDraw(div,fn){
  if(!("IntersectionObserver" in window)){fn();return}
  if(!lazy)lazy=new IntersectionObserver(function(es){es.forEach(function(e){
    if(e.isIntersecting){lazy.unobserve(e.target);e.target._draw()}})},{rootMargin:"300px"});
  div._draw=fn;lazy.observe(div);
}

/* ---------- category view ---------- */
function showCategory(c,preselect){
  var main=$("main");main.innerHTML="";
  var selected={};
  c.rows.forEach(function(r,i){if(r[5]&&(preselect?preselect.indexOf(r[0])>=0:i<c.initial))selected[i]=true});
  main.appendChild(el("h2",{text:c.name}));
  var kind=isDevice(c)?"Physical disk devices":"VM VMDKs";
  var sub=c.rows.length+" instances with data"+(c.nodata?" (+"+c.nodata+" without numeric samples)":"")+" \u00b7 "+kind+" \u00b7 "+c.ylabel;
  main.appendChild(el("p",{cls:"sub",text:sub}));
  var plot=el("div",{cls:"plot"});main.appendChild(plot);
  var tools=el("div",{cls:"tools"});
  var q=el("input",{type:"search",placeholder:"Filter instances..."});
  var top=el("button",{text:"Top "+c.initial});
  var none=el("button",{text:"Clear"});
  tools.appendChild(q);tools.appendChild(top);tools.appendChild(none);
  tools.appendChild(el("span",{cls:"note",text:"Tick rows to plot them (only the "+(D.top?"top "+D.top:"every")+" highest-average instances carry chart data)."}));
  main.appendChild(tools);
  var wrap=el("div",{cls:"tablewrap"}),tbl=el("table",{cls:"cat"});wrap.appendChild(tbl);main.appendChild(wrap);
  var more=el("p",{cls:"note"});main.appendChild(more);
  var order=c.rows.map(function(_,i){return i}),sortKey=null,sortDir=1,shown=PAGE;

  function redraw(){
    var rows=[];c.rows.forEach(function(r,i){if(selected[i])rows.push(r)});
    if(!rows.length){Plotly.purge(plot);plot.innerHTML="<p class='empty'>No instance selected.</p>";return}
    draw(plot,c,rows,c.name);
  }
  function build(){
    var needle=q.value.toLowerCase();
    var idx=order.filter(function(i){return !needle||c.rows[i][0].toLowerCase().indexOf(needle)>=0});
    var head=el("tr");
    ["","Instance","Min","Avg","Max","Samples"].forEach(function(h,k){
      var th=el("th",{text:h+(sortKey===k?(sortDir>0?" \u25b2":" \u25bc"):"")});
      if(k>0)th.onclick=function(){sortBy(k)};head.appendChild(th)});
    tbl.innerHTML="";tbl.appendChild(head);
    idx.slice(0,shown).forEach(function(i){
      var r=c.rows[i],tr=el("tr",{cls:r[5]?"":"off"});
      var td=el("td"),box=null;
      if(r[5]){box=el("input",{type:"checkbox",checked:!!selected[i]});
        box.onchange=function(){if(box.checked)selected[i]=true;else delete selected[i];redraw()};td.appendChild(box)}
      tr.appendChild(td);
      tr.appendChild(el("td",{text:r[0],title:r[5]?"":"stats only (outside the plotted top "+D.top+")"}));
      [r[1],r[2],r[3]].forEach(function(v){tr.appendChild(el("td",{text:fmt(v)}))});
      tr.appendChild(el("td",{text:String(r[4])}));tbl.appendChild(tr)});
    more.textContent="";
    if(idx.length>shown){var b=el("button",{text:"Show "+Math.min(PAGE,idx.length-shown)+" more ("+(idx.length-shown)+" hidden)"});
      b.onclick=function(){shown+=PAGE;build()};more.appendChild(b)}
  }
  function sortBy(k){
    sortDir=sortKey===k?-sortDir:(k===1?1:-1);sortKey=k;
    var key=function(i){var r=c.rows[i];return k===1?r[0].toLowerCase():(r[k-1]===null?-Infinity:r[k-1])};
    order.sort(function(a,b){var x=key(a),y=key(b);return (x<y?-1:x>y?1:0)*sortDir});build();
  }
  q.oninput=function(){shown=PAGE;build()};
  top.onclick=function(){selected={};c.rows.forEach(function(r,i){if(r[5]&&i<c.initial)selected[i]=true});build();redraw()};
  none.onclick=function(){selected={};build();redraw()};
  build();redraw();
}

/* ---------- instance view: one VM (all its disks) or one VMDK/device ---------- */
function showInstances(title,names){
  var main=$("main");main.innerHTML="";
  main.appendChild(el("h2",{text:title}));
  var found=0;
  var blocks=[];
  cats.forEach(function(c){
    var rows=c.rows.filter(function(r){return r[5]&&names.indexOf(r[0])>=0});
    if(rows.length){blocks.push([c,rows]);found+=rows.length}});
  main.appendChild(el("p",{cls:"sub",text:blocks.length+" categories \u00b7 "+names.length+" instance(s). Instances outside the plotted top "+(D.top||"all")+" of a category have no chart data here (see the By category tab for their numbers)."}));
  if(!blocks.length)main.appendChild(el("p",{cls:"empty",text:"No chart data for this selection."}));
  blocks.forEach(function(b){
    var c=b[0],rows=b[1];
    main.appendChild(el("h3",{text:c.name}));
    var t=el("table",{cls:"inst"}),h=el("tr");
    ["Instance","Min","Avg","Max","Samples"].forEach(function(x,k){h.appendChild(el("th",{text:x}))});
    t.appendChild(h);
    rows.forEach(function(r){var tr=el("tr");tr.appendChild(el("td",{text:r[0]}));
      [r[1],r[2],r[3]].forEach(function(v){tr.appendChild(el("td",{text:fmt(v)}))});
      tr.appendChild(el("td",{text:String(r[4])}));t.appendChild(tr)});
    main.appendChild(t);
    var plot=el("div",{cls:"plot"});main.appendChild(plot);
    lazyDraw(plot,function(){draw(plot,c,rows,c.name)});
  });
}

/* ---------- navigation ---------- */
function mark(a){var o=document.querySelector("#tree a.on");if(o)o.classList.remove("on");if(a)a.classList.add("on")}
function link(text,count,fn){var a=el("a",{text:text,title:text});
  if(count!==undefined)a.appendChild(el("span",{cls:"n",text:String(count)}));
  a.onclick=function(){mark(a);fn()};return a}

function buildCategoryNav(){
  var tree=$("tree");tree.innerHTML="";
  var needle=$("filter").value.toLowerCase();
  [["vmdk","VM VMDK categories"],["device","Physical disk devices"]].forEach(function(g){
    var list=cats.filter(function(c){return c.kind===g[0]&&(!needle||c.name.toLowerCase().indexOf(needle)>=0)});
    if(!list.length)return;
    tree.appendChild(el("h3",{text:g[1]}));
    list.forEach(function(c){tree.appendChild(link(c.name,c.rows.length,function(){showCategory(c)}))});
  });
  if(!tree.firstChild)tree.appendChild(el("p",{cls:"empty",text:"No match."}));
}

function buildInstanceNav(){
  var tree=$("tree");tree.innerHTML="";
  var needle=$("filter").value.toLowerCase();
  var vms={},devs={};
  cats.forEach(function(c){c.rows.forEach(function(r){
    if(!r[5])return;
    if(isDevice(c)){devs[r[0]]=true;return}
    var p=split(r[0]);vms[p[0]]=vms[p[0]]||{};vms[p[0]][p[1]||"(VM rollup)"]=r[0]})});
  var vmNames=Object.keys(vms).sort(),devNames=Object.keys(devs).sort();
  var match=function(s){return !needle||s.toLowerCase().indexOf(needle)>=0};
  var filtered=vmNames.filter(function(v){return match(v)||Object.keys(vms[v]).some(match)});
  if(filtered.length){
    tree.appendChild(el("h3",{text:"VMs ("+filtered.length+")"}));
    filtered.forEach(function(vm){
      var d=el("details");if(needle)d.open=true;
      var s=el("summary",{text:vm});d.appendChild(s);
      var disks=Object.keys(vms[vm]).sort();
      d.appendChild(link("All disks of this VM",disks.length,function(){
        showInstances(vm,disks.map(function(k){return vms[vm][k]}))}));
      disks.forEach(function(k){d.appendChild(link(k,undefined,function(){showInstances(vm+" \u00b7 "+k,[vms[vm][k]])}))});
      tree.appendChild(d)})}
  var dfiltered=devNames.filter(match);
  if(dfiltered.length){
    tree.appendChild(el("h3",{text:"Devices ("+dfiltered.length+")"}));
    dfiltered.forEach(function(dv){tree.appendChild(link(dv,undefined,function(){showInstances(dv,[dv])}))})}
  if(!tree.firstChild)tree.appendChild(el("p",{cls:"empty",text:"No match."}));
}

function nav(){mode==="cat"?buildCategoryNav():buildInstanceNav()}
$("tab-cat").onclick=function(){mode="cat";$("tab-cat").className="on";$("tab-inst").className="";nav()};
$("tab-inst").onclick=function(){mode="inst";$("tab-inst").className="on";$("tab-cat").className="";nav()};
$("filter").oninput=nav;
nav();
var first=document.querySelector("#tree a");if(first)first.click();
})();
</script>
</body>
</html>
"""
