"""report.html: one page that says, in plain words, what Landfall did to a library and what happened on QNX.

It is written from results.json (and the run's own log, if the port folder has logs/landfall-run.log), so it
shows nothing that the run did not record. Open it in any browser; it needs no network.
"""
import html
import json
import os

CSS = """
:root{--bg:#181016;--row:#281C24;--ink:#FFFAF4;--mute:#C4BABE;--ok:#76E2A8;--no:#FF7A7A;--pink:#EC4868;--warn:#F4C46A}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--ink);font:30px/1.4 "Segoe UI",system-ui,sans-serif}
main{max-width:1560px;margin:0 auto;padding:56px 40px 120px}
h1{font-size:40px;font-weight:600;color:var(--mute);margin:0}
.big{font-size:92px;font-weight:700;line-height:1.1;margin:18px 0 8px}
.big .n{color:var(--ok)}.big.partly .n{color:var(--warn)}.big.blocked .n{color:var(--no)}
.sub{color:var(--mute);font-size:30px}
.bar{height:26px;border-radius:13px;background:var(--row);margin:30px 0 8px;overflow:hidden;display:flex}
.bar i{display:block;height:100%}.bar .p{background:var(--ok)}.bar .f{background:var(--no)}
.rule{margin:44px 0;padding:30px 38px;border-radius:22px;background:var(--row);border-left:10px solid var(--pink);font-size:36px}
.rule b{color:var(--pink)}
h2{font-size:48px;margin:64px 0 22px}
.step{display:flex;gap:28px;align-items:flex-start;background:var(--row);border-radius:20px;padding:24px 30px;margin:14px 0}
.ic{flex:none;width:64px;height:64px;border-radius:50%;display:grid;place-items:center;font-size:38px;font-weight:700;color:#181016}
.ok .ic{background:var(--ok)}.no .ic{background:var(--no)}.info .ic{background:var(--mute)}.warn .ic{background:var(--warn)}
.what{font-size:36px;font-weight:600}.why{color:var(--mute);font-size:28px;margin-top:6px}
.tag{display:inline-block;font-size:24px;font-weight:700;padding:2px 14px;border-radius:10px;margin-left:12px;vertical-align:middle;color:#181016}
.ok .tag{background:var(--ok)}.no .tag{background:var(--no)}.warn .tag{background:var(--warn)}.info .tag{background:var(--mute)}
code,pre{font-family:Consolas,"Cascadia Mono",monospace}
code{font-size:.9em;color:var(--ink);background:#3a2a34;padding:1px 8px;border-radius:8px}
table{width:100%;border-collapse:separate;border-spacing:0 10px}
td,th{padding:16px 26px;text-align:left}th{color:var(--mute);font-weight:600;font-size:26px}
tbody tr{background:var(--row)}tbody td:first-child{border-radius:16px 0 0 16px}tbody td:last-child{border-radius:0 16px 16px 0}
.chip{display:inline-block;min-width:118px;text-align:center;font-weight:700;font-size:26px;padding:4px 16px;border-radius:12px;color:#181016}
.chip.pass{background:var(--ok)}.chip.fail,.chip.crash,.chip.hung,.chip.error,.chip.lost{background:var(--no)}
details{margin-top:10px}summary{cursor:pointer;color:var(--mute);font-size:26px}
pre{white-space:pre-wrap;font-size:24px;line-height:1.35;background:#0C0A10;border-radius:14px;padding:18px 22px;margin:10px 0 0;color:#E8E0E4}
.log pre{font-size:22px;max-height:none}
.foot{color:var(--mute);font-size:26px;margin-top:60px}
"""


def _e(text):
    return html.escape(str(text), quote=False)


def _code(text):
    """Escape, then show `quoted` names as code."""
    parts = _e(text).split("`")
    return "".join("<code>%s</code>" % p if i % 2 else p for i, p in enumerate(parts))


def _step(kind, icon, what, why="", tag="", more="", sid=""):
    return ('<div class="step %s"%s><div class="ic">%s</div><div><div class="what">%s%s</div>%s%s</div></div>'
            % (kind, ' id="%s"' % sid if sid else "", icon, what, '<span class="tag">%s</span>' % tag if tag else "",
               '<div class="why">%s</div>' % why if why else "", more))


def _output(lines, label="What the test printed on QNX"):
    if not lines:
        return ""
    return "<details><summary>%s</summary><pre>%s</pre></details>" % (label, _e("\n".join(lines)))


def render(s, log_text=None):
    t, lib = s["tests"], s["library"]
    n, total = t["passed"], t["frozen"]
    level = "" if s["status"] == "ported" else "partly" if n else "blocked"
    rules = [p for p in s["patch_list"] if p["id"].startswith("R")]
    tries = [p for p in s["patch_list"] if p["id"].startswith("T")]
    first = s.get("first_run")
    final = {r["name"]: r for r in s["results"]}
    out = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Landfall report: %s</title>'
           '<meta name="viewport" content="width=device-width,initial-scale=1"><style>%s</style></head><body><main>'
           % (_e(lib), CSS)]
    out.append('<h1 id="top">Landfall report &middot; %s</h1>' % _e(lib))
    out.append('<div class="big %s" id="headline"><span class="n">%d of %d</span> tests pass on QNX 8.0</div>'
               % (level, n, total))
    out.append('<div class="sub">%s, at upstream commit <code>%s</code>.<br>Built with %s. Tested on %s.</div>'
               % ("The library's own tests" if total else "No tests", _e(s["commit"][:10]),
                  _e(s["toolchain"]), _e(s["target"] or "no target")))
    if total:
        out.append('<div class="bar"><i class="p" style="width:%.2f%%"></i><i class="f" style="width:%.2f%%"></i></div>'
                   % (100.0 * n / total, 100.0 * (total - n) / total))
    out.append('<div class="rule" id="rule"><b>The rule:</b> a patch stays only if no test that passed starts failing. '
               "The project's own tests are never edited or skipped.</div>")

    out.append('<h2 id="story">What happened</h2>')
    names = ", ".join("<code>%s</code>" % _e(r["name"]) for r in s["results"])
    out.append(_step("info", "1", "Wrote down the project's own tests before changing anything",
                     "%d tests from <code>%s</code>: %s" % (total, _e(t["frozen_from"] or "?"), names), sid="s-freeze"))
    for i, p in enumerate(rules, 1):
        out.append(_step("no", "&#x2717;", "Build %d failed" % i, _code(p["trigger"]), sid="s-build%d" % i))
        out.append(_step("ok", "&#x2713;", "Fixed by rule %s <code>%s</code>" % (_e(p["id"]), _e(p["rule"])),
                         _code(p["why"]) + "<br>Changed: %s" % ", ".join("<code>%s</code>" % _e(f) for f in p["files"]),
                         "kept", sid="s-rule%d" % i))
    if rules or s["target"]:
        out.append(_step("ok", "&#x2713;", "Build %d succeeded" % (len(rules) + 1), "The test list is unchanged.",
                         sid="s-built"))
    if first:
        bad = [r for r in first["results"] if r["status"] != "pass"]
        np = sum(1 for r in first["results"] if r["status"] == "pass")
        more = "".join('<div class="why"><code>%s</code> (%s): %s</div>' % (_e(r["name"]), _e(r["status"]), _code(r["diagnosis"]))
                       for r in bad)
        out.append(_step("warn" if bad else "ok", "&#x25B6;", "Ran all %d tests on QNX 8.0: %d pass" % (len(first["results"]), np),
                         "Every test ran on the target under a timer. Why the others fail:" if bad else "", "", more, sid="s-first"))
    elif s["target"]:
        out.append(_step("warn" if n < total else "ok", "&#x25B6;", "Ran all %d tests on QNX 8.0: %d pass" % (total, n),
                         "Every test ran on the target under a timer.", sid="s-first"))
    for p in tries:
        kept = p["status"] == "kept"
        what = "Patch %s <code>%s</code>" % (_e(p["id"]), _e(p["rule"].replace("candidate ", "")))
        why = _code(p.get("reason", ""))
        if p.get("tests"):
            why += "<br>Tests before: %s. After: %s." % (_e(p["tests"]["before"].split(",")[0] + "," + p["tests"]["before"].split(",")[1]),
                                                          _e(p["tests"]["after"].split(",")[0] + "," + p["tests"]["after"].split(",")[1]))
        more = "".join('<div class="why"><code>%s</code>: %s</div>' % (_e(r["name"]), _code(r.get("diagnosis", "")))
                       for r in p.get("regressions", []))
        out.append(_step("ok" if kept else "no", "&#x2713;" if kept else "&#x2717;", what, why,
                         "kept" if kept else ("refused" if "changes the project's own tests" in p.get("reason", "") else "rolled back"),
                         more, sid="s-%s" % p["id"].lower()))
    out.append(_step("ok" if not level else "warn" if n else "no", "&#x2605;",
                     "Result: %d of %d tests pass" % (n, total),
                     "%d patch(es) tried: %d kept, %d rejected." % (s["patches"]["tried"], s["patches"]["kept"], s["patches"]["rejected"]),
                     sid="s-result"))

    out.append('<h2 id="tests">Every test, on QNX 8.0</h2><table><thead><tr><th>Test</th>%s<th>Now</th></tr></thead><tbody>'
               % ("<th>First run</th>" if first else ""))
    firsts = {r["name"]: r["status"] for r in (first or {}).get("results", [])}
    for r in s["results"]:
        cells = '<td><code>%s</code>%s</td>' % (_e(r["name"]), _output(r.get("last_output")))
        if first:
            st = firsts.get(r["name"], "?")
            cells += '<td><span class="chip %s">%s</span></td>' % (st, st.upper())
        cells += '<td><span class="chip %s">%s</span></td>' % (r["status"], r["status"].upper())
        out.append("<tr>%s</tr>" % cells)
    out.append("</tbody></table>")
    if s["blocking"]:
        out.append('<h2 id="blocking">Still blocking</h2>')
        for b in s["blocking"]:
            out.append(_step("no", "!", _code(b.split(":", 1)[0]), _code(b.split(":", 1)[1] if ":" in b else "")))
    if s.get("target_tools"):
        out.append('<div class="sub">Given to the target for the tests: %s.</div>'
                   % ", ".join("<code>%s</code> (the SDP's <code>%s</code>)" % (_e(k), _e(v)) for k, v in s["target_tools"].items()))
    out.append('<h2 id="folder">The port folder</h2><div class="sub">Next to this page: <code>patches/</code> (one commit per fix), '
               "<code>build-qnx.sh</code>, <code>run-tests-qnx.sh</code>, <code>frozen-tests.json</code>, "
               "<code>results.json</code>%s and <code>logs/</code>. Apply the patches to a clone of %s at commit <code>%s</code> "
               "and build with the QNX SDP 8.0 environment loaded.</div>"
               % (", <code>rejected/</code>" if tries and any(p["status"] == "rejected" for p in tries) else "",
                  _e(s["upstream"]), _e(s["commit"][:10])))
    if log_text:
        out.append('<h2 id="log">The run, as Landfall printed it</h2><div class="log"><pre>%s</pre></div>' % _e(log_text.strip()))
    out.append('<div class="foot">Written by Landfall on %s from <code>results.json</code>.</div></main></body></html>'
               % _e(s["when"].replace("T", " ")))
    return "\n".join(out)


def write(port_dir):
    with open(os.path.join(port_dir, "results.json"), encoding="utf-8") as f:
        s = json.load(f)
    log = os.path.join(port_dir, "logs", "landfall-run.log")
    text = open(log, encoding="utf-8").read() if os.path.exists(log) else None
    path = os.path.join(port_dir, "report.html")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(render(s, text))
    return path
