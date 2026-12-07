// Inline Markdown cases agents actually write (CJK punctuation next to markers, bare URLs in bold
// or Chinese text). Run: node apps/swarm/ios/scripts/markdown-cases.js
"use strict";
const assert = require("assert");
const path = require("path");
global.window = {};
global.document = {};
require(path.join(__dirname, "../Swarm/Web/markdown.js"));
const md = window.SwarmMarkdown;
const html = (s) => md.render(s).replace(/^<p>|<\/p>$/g, "").replace(/ rel="noopener noreferrer"/g, "");
const a = (u) => `<a href="${u}">${u}</a>`;

const cases = [
  ["**17:50 定时汇报（第 16 轮，实时看板 http://127.0.0.1:8878/）**:",
    `<strong>17:50 定时汇报（第 16 轮，实时看板 ${a("http://127.0.0.1:8878/")}）</strong>:`],
  ["前**加粗（x）**后，*斜（y）*尾", "前<strong>加粗（x）</strong>后，<em>斜（y）</em>尾"],
  ["**粗体：** 内容", "<strong>粗体：</strong> 内容"],
  ["见 http://a.com/x。下一句", `见 ${a("http://a.com/x")}。下一句`],
  ["访问http://a.com，然后", `访问${a("http://a.com")}，然后`],
  ["**http://a.com/x**", `<strong>${a("http://a.com/x")}</strong>`],
  ["~~https://a.com~~", `<del>${a("https://a.com")}</del>`],
  ["**[链接](https://a.com)**", '<strong><a href="https://a.com">链接</a></strong>'],
  ["见 <https://a.com/x?a=1&b=2>", `见 ${a("https://a.com/x?a=1&amp;b=2")}`],
  ["(see https://a.com/b)", `(see ${a("https://a.com/b")})`],
  ["https://en.wikipedia.org/wiki/Foo_(bar).", `${a("https://en.wikipedia.org/wiki/Foo_(bar)")}.`],
  ["[wiki](https://en.wikipedia.org/wiki/Foo_(bar)) ok", '<a href="https://en.wikipedia.org/wiki/Foo_(bar)">wiki</a> ok'],
  ["x=http://no.com", "x=http://no.com"],
  ["2 * 3 * 4 and **a** *b*", "2 * 3 * 4 and <strong>a</strong> <em>b</em>"],
  ["***x***", "<em><strong>x</strong></em>"],
  ["snake_case_name and _it_", "snake_case_name and <em>it</em>"],
  ["\\*not\\* and 2\\*3", "*not* and 2*3"],
  ["**看 `a*b`（备注）**后文", "<strong>看 <code>a*b</code>（备注）</strong>后文"],
  // File links: a plain path, one that names its machine (file://host/… or machine:/…), and localhost as no machine.
  ["[a](file:///home/w/a.png)", '<a class="md-link-file" href="file:///home/w/a.png" data-open-file-path="/home/w/a.png">a</a>'],
  ["[b](file://cloud-host/home/w/b.png)", '<a class="md-link-file" href="file://cloud-host/home/w/b.png" data-open-file-path="cloud-host:/home/w/b.png">b</a>'],
  ["[c](cloud-host:/home/w/c.py#L3-L5)", '<a class="md-link-file" href="cloud-host:/home/w/c.py#L3-L5" data-open-file-path="cloud-host:/home/w/c.py" data-line-start="3" data-line-end="5">c</a>'],
  ["[d](file://localhost/tmp/d.txt)", '<a class="md-link-file" href="file://localhost/tmp/d.txt" data-open-file-path="/tmp/d.txt">d</a>'],
];
let failed = 0;
for (const [src, want] of cases) {
  const got = html(src);
  if (got !== want) {
    failed++;
    console.error(`FAIL ${JSON.stringify(src)}\n  want ${want}\n  got  ${got}`);
  }
}
assert.strictEqual(md.render("• 一\n• 二"), "<ul><li>一</li><li>二</li></ul>");
// Your own messages: styled, but every character of the source stays in the text.
const src = (s) => md.renderSource(s).replace(/<span class="md-mk">([^<]*)<\/span>/g, "[$1]");
const textOf = (h) => h.replace(/<[^>]+>/g, "").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, "&");
const sourceCases = [
  ["**粗** 和 *斜*", "<strong>[**]粗[**]</strong> 和 <em>[*]斜[*]</em>"],
  ["> 引用 **a**", '<span class="md-src-quote">[&gt; ]引用 <strong>[**]a[**]</strong></span>'],
  ["2 * 3 * 4", "2 * 3 * 4"],
  ["snake_case_name", "snake_case_name"],
  ["`a*b*c`", '<code class="md-src-code">[`]a*b*c[`]</code>'],
  ["~~删~~", "<del>[~~]删[~~]</del>"],
  ["[链接](https://a.com)", '<span class="md-src-link">[[]链接[](https://a.com)]</span>'],
  ["## 标题", '<strong class="md-src-heading">[## ]标题</strong>'],
  ["- 项", '<span class="md-src-list">- </span>项'],
  ["```\n**x**\n```", '[```]\n<code class="md-src-code md-src-block">**x**</code>\n[```]'],
  ["<b>&", "&lt;b&gt;&amp;"],
];
for (const [s, want] of sourceCases) {
  const got = src(s);
  if (got !== want) {
    failed++;
    console.error(`FAIL source ${JSON.stringify(s)}\n  want ${want}\n  got  ${got}`);
  }
  assert.strictEqual(textOf(md.renderSource(s)), s, `source text kept for ${JSON.stringify(s)}`);
}
const mention = Object.assign(/@\[([^\]\n]+)\]/y, { html: (m) => `<i>@${m[1]}</i>` });
assert.strictEqual(md.renderSource("**看 @[a*b]**", mention), '<strong><span class="md-mk">**</span>看 <i>@a*b</i><span class="md-mk">**</span></strong>');
// A known agent's @id alone in inline code is that agent, like a bare @id; other code stays code.
md.mention = (id) => (id === "lead" ? "<i>lead</i>" : null);
assert.strictEqual(html("问 `@lead` 和 @lead，`@types/node` `@nobody` `a @lead`"),
  "问 <i>lead</i> 和 <i>lead</i>，<code>@types/node</code> <code>@nobody</code> <code>a @lead</code>");
// An id swarmd can make: one character, or starting with a digit. And Chinese runs straight into a
// mention, so the character before an @id is a word only when it is ASCII (app-bugs#114).
md.mention = (id) => (["lead", "c", "2fa"].includes(id) ? `<i>${id}</i>` : null);
assert.strictEqual(html("已经开了@lead（用 Claude），问 @c 和 @2fa，x@lead 不动"),
  "已经开了<i>lead</i>（用 Claude），问 <i>c</i> 和 <i>2fa</i>，x@lead 不动");
md.mention = null;
// Multi-line highlightLines keeps spans closed on every line (block comments & Python triple quotes).
const blockLines = md.highlightLines("/* line 1\nline 2 */\nconst x = 1;", "js");
assert.strictEqual(blockLines.length, 3);
assert.strictEqual(blockLines[0], '<span class="tok-com">/* line 1</span>');
assert.strictEqual(blockLines[1], '<span class="tok-com">line 2 */</span>');
const pyLines = md.highlightLines('x = """hello\nworld"""\nreturn x', "python");
assert.strictEqual(pyLines[0], 'x = <span class="tok-str">&quot;&quot;&quot;hello</span>');
assert.strictEqual(pyLines[1], '<span class="tok-str">world&quot;&quot;&quot;</span>');
assert.ok(pyLines[2].includes('<span class="tok-kw">return</span>'));
// Local Markdown relative images and file links resolve against fileBaseDir.
md.fileBaseDir = "/home/user/artifacts/demo";
md.fileMachine = "cloud";
assert.ok(md.render("![fig](./figs/a.png)").includes('src="swarm://api/v1/fs/home/user/artifacts/demo/figs/a.png?machine=cloud"'));
assert.ok(md.render("[next](../other/b.md#L4-L8)").includes('data-open-file-path="cloud:/home/user/artifacts/other/b.md" data-line-start="4" data-line-end="8"'));
md.fileBaseDir = "";
md.fileMachine = "";
if (failed) process.exit(1);
console.log(`markdown cases: ${cases.length + sourceCases.length + 7} passed`);
