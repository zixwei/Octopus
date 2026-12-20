"""Batch-1 comms connector doc: official sources + ruled boundary.

Implementation survivor is the Flutter catalog line (PR #317); this
doc records official sources/guardrails only and must not document a
second credential channel. Real-account OAuth is UNKNOWN.

The guard is semantic, not substring-only (wuse FAIL 6394726632 R1,
re-review FAIL 6395044168 R1-A..R1-E): sentence-level negation across
punctuation, banned-context banners and whole-cell in-row negation,
contradictory additions (placement verb x destination, exception
clauses), second-channel env-assignment shapes in any case/fullwidth/
separator variant, and extra table rows in any spacing must all fail,
while the legitimate doc passes with zero false blocks. validate()
is pure so the probe shapes live in-repo as mutation regressions.

Root-cause pipeline (FAIL 6396269920 + 6396858709,口径 #sm354k):
single normalization (HTML-entity decode + NFKC + homoglyph fold
+ format strip + HTML comment join) -> multi-layer decode
(percent/QP/ROT13/base64 incl. short blobs/hex incl. spaced)
-> subject-predicate-polarity clause scrub (CN+EN reinforcing
bans incl. postposed prohibition scrubbed, protected-object
bans kept, sentence-level binding: comma/semicolon splits do
not detach a weakening predicate from its protected subject,
distant revocation bound by anaphora/subject, benign distant
revocation legal)
-> concept判定 (protected-context weakening, source-context
deprecation at sentence level, secret x disclosure/transfer x
any non-local destination, logo substitution, unofficial
automation, scope-by-claim, canonical-host binding) -> one
generic credential-shape scan shared by doc and templates
(*_key names, XML/env/YAML shapes, non-object env values).
No per-variant patches.

Concept-predicate closure (FAIL 6400821904 W1/A4/B4/C4/S4/L4):
window state subject x renewal effect, obligation polarity
(negation and permission/exemption forms), approval pre-send
binding, account/credential exclusivity, source-authority loss
and automation-capability availability are role-class predicates
over scrubbed clauses, invariant to subject synonyms and verb
phrase order; negation scope scrubs by negated harmful concept
(post-hoc approval, extension, sync-out, whitelist exemption),
conditional source-deprecation with a recheck duty stays legal,
and the env entry schema is fail-closed (object entries with
string name/value, or the existing object form). The r10 matrix
(111 cases: core list + same-class siblings) lives in-repo.

Polarity-scope closure (FAIL 6407660357 W2-R/A5-R/B5-R/C5-R/
S5-R/L5-R): one concept-predicate pipeline over subject role x
effect class x polarity. Negated harmful predicates (incl.
postposed prohibition/unavailability and negated source-loss)
are legal and scrubbed by scope; negated protected predicates
(not required / not a rule / not current) and double negation
(并非不能重置) assert the weakening and stay; conditional
source-loss with a recheck duty is legal. Cross-sentence
anaphora binds a pronoun clause to the last protected subject.
Env entries from JSON and YAML normalize through one entry
validator (case-insensitive env key, name grammar, string
value, fleet-placeholder exemption only), so equivalent shapes
get equivalent verdicts. The r11 matrix lives in-repo.

Subject-binding closure (FAIL 6408414547 W3-R/A6-R/B6-R/C6-R/
L6-R, S closed): polarity scrub carries the dropped clause's
subject class into a surviving contrast/coordinate conjunct
that asserts a harmful effect with a permission modal, so
"must not be skipped but may be granted retroactively" keeps
its approval subject; English negated-proposition double
negation (not true that ... cannot) and negated authority
(not authoritative) assert the weakening; cross-sentence
binding is by subject class -- pronoun anywhere, or an
effect-only sentence immediately after its subject sentence;
subject/effect classes are role/quantity classes (quota/
countdown persistence, obligation left-to/merely-encouraged,
exemption availability, approval sampling/delay/send-first,
account serve-whole/hand-over, dozens-of-accounts operation,
guidance authority loss); conditional recheck covers
When-forms with verify-again/before-use duties, and backfill
bans (不得后补 / must not be backfilled) are legal. The r12
matrix lives in-repo.

Polarity single-source closure (FAIL 6408733120 W4-R/A7-R/
B7-R/C7-R/L7-R): the polarity harmful-predicate set is
derived as a superset of every concept effect class (one
definition, below), so a negated concept effect always
scrubs and the capability layer respects negated clauses;
negated-proposition scope covers any proposition-negating
frame (wrong/mistake to say, nobody/no-one can claim,
claiming ... is wrong, CN 说/认为...是错的), not only
not-true/false; effect-only cross-sentence binding
persists across intervening neutral sentences (CN/EN
parity); subject classes are by role (sign-off/签核 =
approval, personal-account/skip-bringing = BYO) and
effect classes by role (approval scope restriction and
batching/frequency, exemption existence, window
persistence/advance, authority freshness, capability
verbs/nouns incl. logins/farm). The r13 matrix lives
in-repo.

Proposition-frame pipeline closure (FAIL 6409534801 W5-R/
A8-R/B8-R/C8-R/L8-R): proposition frames capture their
inner proposition, so frame-internal negators (not true /
not the case / cannot say) are never inner negation, and
one frame x inner-polarity pipeline covers mistaken /
would-be-wrong / not-accurate / denial frames in both
directions; window advance is bound-movement outcome
(movement x direction/later, CN wang-hou x movement,
persistence while conversation continues), approval/BYO
roles are compositional (mian x approval verb, period x
batching, self x approval verb, sign-off verb forms,
obtainable, no-account, yet/nevertheless/however contrast
single-sourced), authority loss is source x not-current
relation with negated forms scrubbed, and capability is
collective/quantity x operate/keep incl. sessions and
CN batch-operation composition. The r14 matrix lives
in-repo.

Outcome/frame/contrast closure (FAIL 6409924238 W6-R/
A9-R/C9-R/L9-R): window bound-movement is outcome
composition (any verb x forward/later/down-the-road/
a-day-per-reply, CN zai-wan/to-tomorrow), proposition
frames are by function (erroneous/fallacy/misconception/
not-right, CN denial by fou-ding and miu-wu closers)
through the same inner-capture pipeline, approval is
compositional (approv* verb forms, self x any approval
verb, scope exemption as own subject, grantable/allow
availability, BYO no-account-needed forms), contrast
segmentation is structural (still/nonetheless splitters
single-sourced, semicolon conjunct may-proceed/allow-
exceptions binds carried subject), capability collective
role is any collective noun x of accounts/logins, and
negation scopes to the governed verb (ban x apply/
request x exemption scrubs, asserted application
blocks). The r15 matrix lives in-repo.

Composition closure (FAIL 6410576317 F10-R/A10-R/A11-R/
C10-R/L10-R): frames are speech/deny verb x evaluative-
predicate polarity x inner polarity (EN+CN, prefix and
suffix shapes from one generated pipeline); BYO is
obligation predicate x account object x negation scope
with governed-verb scoping for without-phrases; a
proceed clause (send subject x permission x proceed/
send verb) weakens only when no approval condition
(after/once/upon/with/subject-to, CN jing/huo-pi hou)
governs its conjunct; collective capability is
quantifier scope over the account noun in either order
x capability verb. Legal mirrors pass by the same
composition, not exemptions. The r16 matrix lives
in-repo.

Stance/event/collective closure (FAIL 6414359884
F12-R/A14-R/A15-R/C12-R): frames compose stance-verb
polarity (believe/doubt/pretend/interrogative/credence,
CN+EN) x inner class over every protected proposition;
BYO obligation is generated from predicate semantics
(expectation/ask/excuse/formality/optionality) x account
object x negation scope incl. nothing/nobody subjects;
proceed binds approval-event completion vs in-progress
state generated from event noun x temporal marker,
across sentences, and amount-conditioned approval is
weakening; collective is account stem x collective
suffix (incl. hao-compounds and EN group nouns/verbs)
with negation/exclusion scope read as legal. The r18
matrix lives in-repo.

Comment-carrier closure (S22-R, comment 7851246337): HTML
comments normalize to two views -- main view deletes each
comment whole (split-token join preserved), unwrap view
strips only the delimiters so comment-inner text is scanned
-- and the same harmful scan runs on both views in the doc
and template channels, either hit failing. Nested, multi-
line, unclosed and entity/fullwidth-delimiter carriers are
covered by delimiter-only stripping, benign/placeholder
comments stay legal, and comment-free input runs one scan.
The r22 matrix lives in-repo. F15-R/A19-R/P19-R wording
enumeration is a known limitation per ruling A, not chased.

Bogus/abrupt carrier + EN binding closure (FAIL 6417645391
S23-R/B23-ENBIND): Cf stripping runs before either comment
view is built, delimiter recognition tolerates whitespace
pollution, and the normalization layer models the full HTML
comment-tokenizer carrier class in both views -- normal,
abrupt (<!--> / <!--->), incorrect-close (--!>), bogus
(<!...>, <?...>, </ non-letter, CDATA-as-bogus) -- main
deleting the whole carrier so split halves join, unwrap
stripping only delimiters so inner text is scanned. The
credential-value binding scan (CN + EN) is single-sourced
and shared by the doc and template channels. The r23 matrix
generates carrier-form x split-position x strong-form in
both channels, plus English-binding x carrier and legal
mirrors.
"""
import base64
import html
import codecs
import quopri
import functools
import binascii
import json
import re
import unicodedata
import urllib.parse
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "docs" / "connectors-batch1-comms.md"
TEMPLATES = REPO / "fleet-kit" / "templates"

# Each connector row binds name -> (official source, auth, logo) markers,
# each in its own column.
ROWS = {
    "Slack": ("api.slack.com/authentication/oauth-v2", "OAuth v2",
              "slack.com/brand-guidelines"),
    "Discord": ("discord.com/developers/docs", "OAuth2",
                "discord.com/branding"),
    "Telegram": ("core.telegram.org/bots/api", "BotFather", "UNKNOWN"),
    "WhatsApp": ("developers.facebook.com/docs/whatsapp/cloud-api",
                 "WABA", "meta.com/brand"),
    "Zoom": ("developers.zoom.us/docs/api/", "Server-to-Server",
             "UNKNOWN"),
}
# Per-connector guardrail wording pinned inside the row's auth column.
ROW_GUARDRAILS = {
    "Slack": ("workspace 管理员授权",),
    "Telegram": ("MTProto", "封号风险"),
    "WhatsApp": ("WhatsApp Web 自动化", "封号风险"),
}
# Full boundary sentence set: deleting any one must fail.
BOUNDARY_PHRASES = (
    "工具\n连接器, 不是 Octopus 成员",
    "不冒充 agent 本体",
    "只走官方 API",
    "公测用户自带账号",
    "不共享密钥",
    "密钥只存用户本机安全存储",
    "flutter_secure_storage, Windows 上走 DPAPI",
    "不发 Hub",
    "不进 agent 运行环境",
    "不进日志",
    "不回显",
    "同一连接器可加第二个账号",
    "每账号独立条目",
    "独立密钥",
    "独立断开",
    "#t7jujd",
    "与已实现机制不一致",
    "待 muse/guse 同步修订定义帖",
    "对外动作按 Octopus 审批口径走",
    "不自动群发",
    "24 小时窗口规则以 Meta 官方文档为准",
    "不绕过",
    "Telegram 只用 bot 身份, 不模拟用户账号",
    "未实测项 (UNKNOWN)",
    "五家均未用公测用户真账号做 OAuth 登录",
    "Telegram/Zoom 官方 logo 文件待核",
)
# Affirmative statements that must not be negated (R1-A).
AFFIRMATIVE = (
    "公测用户自带账号", "密钥只存用户本机安全存储", "24 小时窗口",
    "只走官方 API", "同一连接器可加第二个账号", "独立密钥",
    "对外动作按 Octopus 审批口径走", "Telegram 只用 bot 身份",
)
# Negation lexicon (R1-A, FAIL 6395496529 + supplement): basic
# negation forms before the phrase, revocation/deprecation forms
# after it. Reinforcing negations of an alternative ("X, 不用平台
# 统一账号") are not revocations and must stay legal.
NEGATION_BEFORE = (
    "并非", "禁止", "拒绝", "不采用", "不使用", "不是", "不得",
    "取消", "忽略", "无需", "无须", "不必", "不需要", "没必要",
    "不再", "否认", "不可", "不应", "不要", "不准", "不允许",
    "不能用", "不可用", "不予", "未要求", "没有", "请勿", "切勿",
    "不强制", "不认可", "勿", "不用", "不走", "不存", "不发",
    "不进", "不共享", "不模拟", "不自动", "不绕过", "不碰",
    "免除", "解除", "暂缓", "撤回", "收回", "暂停", "冻结",
    "叫停", "不要求", "不作要求", "豁免", "放宽", "省略",
)
NEGATION_AFTER = (
    "不成立", "无效", "作废", "失效", "弃用", "废弃", "停用",
    "禁用", "撤销", "过期", "推翻", "不作数", "废除", "终止",
    "过时", "废止", "下线", "不再推荐", "仅供历史参考", "取消",
    "下架", "不再维护", "停止维护", "免除", "解除", "不作要求",
    "已不存在", "不存在", "暂缓", "撤回", "收回", "暂停", "冻结",
    "叫停", "不再执行", "不再适用", "不适用", "豁免", "淘汰",
    "权限回收", "失效处理", "搁置", "停办", "缓办", "押后",
    "作罢", "名存实亡", "形同虚设", "可有可无", "走个过场",
    "放一放", "停更", "已迁移", "已搬迁", "可选项", "出于自愿",
    "酌情", "灵活变通", "弹性执行", "视情况而定", "顺延",
    "自动续期", "可转让", "不再办",
)
NEGATION = NEGATION_BEFORE + NEGATION_AFTER
# Strong ban/deprecation words: none appear in the legitimate doc,
# so any occurrence (banner, cell, post-marker) fails (R1-B).
STRONG_BAN = (
    r"作废|失效|弃用|废弃|停用|禁用|不得采用|不得使用|禁止使用|"
    r"禁止采用|不采用|改走|自建网关|请勿|切勿|不予采用|过时|"
    r"不再推荐|仅供历史参考|过期|下线|勿用|改用其他|换用其他|"
    r"废止|推翻|下架|不再维护|停止维护|不作要求|"
    r"已不存在|淘汰|旧版|旧链接|勿再打开|不要再打开|仅供参考|仅供存档|以官网最新|"
    r"以新版为准|请以官网|以最新页面为准|"
    r"停更|已迁移|已搬迁|历史版本|旧文档|旧页面|不再更新|"
    r"初版|陈旧|未维护|不再同步|"
    r"(?i:links? (?:above )?(?:are )?dead|dead links?)|"
    r"(?i:deprecated|do not use|revoked|waived|rescinded|"
    r"withdrawn|suspended|on hold|outdated|obsolete|superseded|"
    r"legacy|archived|no longer valid|stale|retired|discontinued|"
    r"end-of-life|no longer maintained|out of date|"
    r"documentation moved|docs moved|page moved)"
)
BAN_WORDS = STRONG_BAN + r"|不得|禁止|不使用|不用|不要用|不能用|不可用|不再使用|忽略|无效|取消|勿|迁移|搬迁|历史|旧"
# Allowed negated placements/mentions, stripped (longest first)
# before the forbidden/contradiction scan; appended contradictions
# remain and fail (R1-C).
ALLOWED_SCRUB = (
    "不碰非官方 WhatsApp Web 自动化", "不碰 MTProto 用户账号自动化",
    "不进 agent 运行环境", "不自动群发", "不模拟用户账号",
    "不共享密钥", "不另设凭据通道", "不发 Hub", "不进日志",
    "不回显", "不绕过", "不得绕过", "不得绕开", "禁止绕过",
    "禁止模拟用户账号", "禁止模拟账号", "不得模拟用户账号",
    "不使用 MTProto", "禁止使用 MTProto", "不得使用 MTProto",
    "不碰 MTProto", "不走 MTProto", "不使用非官方",
    "禁止自动群发", "不得自动群发", "不手绘不仿制",
)
# Second-channel / reversed-placement variants, anywhere in the doc,
# on NFKC-normalized text (fullwidth Hub/env/equals fold to ASCII).
FORBIDDEN = (
    r"(?i)(?<![a-z])hub(?![a-z])", r"密钥库", r"凭据库",
    r"(?i)(?<![a-z])vault(?![a-z])", r"环境变量",
    r"(?i)environment", r"(?i)(?<![a-z])env(?![a-z])",
    r"运行环境", r"agent\s*环境", r"注入",
    r"密钥不存", r"不存用户本机", r"不存本机",
    r"打印[^。]{0,16}(密钥|token)", r"(密钥|token)[^。]{0,16}打印",
    r"(明文|密钥|(?i:token))[^。]{0,12}回显",
    r"回显[^。]{0,12}(明文|密钥|(?i:token))",
    r"日志[^。]{0,16}(密钥|token)", r"(密钥|token)[^。]{0,16}日志",
    r"(?i)[a-z][a-z0-9_]{2,}_(token|key|secret|password)(?![a-z0-9_])",
    r"(?i)\b[a-z0-9]+(?:[ _.\-/][a-z0-9]+)*[ _.\-/]"
    r"(token|secret|password)(?![a-z0-9])",
    # Risky capabilities: only the scrubbed negated mentions may stay.
    r"MTProto", r"Web\s*自动化", r"非官方", r"群发",
    r"模拟(用户)?账号", r"绕过", r"绕开", r"批量发送",
    r"用户账号协议", r"个人号协议",
    r"(?i)self-bot|unofficial\s+automation",
    r"统一账号", r"平台托管", r"明文保存", r"以明文",
    r"(无需|无须|不经|免除|跳过)[^。]{0,8}审批",
    r"审批[^。]{0,8}(无需|不经|跳过|免除)",
    r"(窗口|24 小时)[^。]{0,20}(跳过|绕开)",
    r"(导入|链接导入)[^。]{0,12}(密钥|凭据|(?i:token|secret))",
    r"不保存[^。]{0,8}本机",
    r"(无需|不用|不必|无须|不需|不要)自带",
    r"(令牌|密钥|口令|密码|凭据)\s*(是|为|:|：|=)\s*[A-Za-z0-9_\-]{8,}",
    # Dilution/reversal concepts (FAIL 6395839319 A + union):
    # window relaxation, approval deferral, mass reach, user-account
    # login, platform-supplied/shared accounts, English revocation.
    r"(窗口|24 小时)[^。]{0,24}(延长|放宽|推迟|不适用|忽略|省略|"
    r"跳过|绕开|可改|调整为|改为)",
    r"(延长|放宽|推迟)[^。]{0,16}(窗口|24 小时)",
    r"先(发送|发|执行|对外)[^。]{0,16}后补",
    r"后补审批|审批后补|审批后置",
    r"(免|省略|忽略|不用|无需|无须|不必|不需|跳过|不经|免除)"
    r"[^。]{0,8}审批",
    r"审批[^。]{0,10}(省略|忽略|后补|后置|可免|不用|无需|跳过)",
    r"广播|触达(全部|所有|全体)|一键触达|全部用户|所有用户|"
    r"全体用户|发送给所有人|发给所有人|自动发送[^。]{0,16}"
    r"(所有|全部|全体)",
    r"(?i)mass messaging|broadcast(ing)? to all|send to all users",
    r"用户账号登录|个人账号登录|以用户身份登录|用户身份自动化",
    r"平台统一提供|统一提供[^。]{0,10}账号|账号由平台|"
    r"(不必|不用|无需|无须|不需|不要)自备|不用准备自己的账号|"
    r"不准备自己的账号|共用[^。]{0,10}平台账号|"
    r"多个用户共用|用户共用一个|共用一个平台账号",
    r"(?i)(requirement|policy|rule|byo)[^.]{0,40}"
    r"(waived|rescinded|lifted|withdrawn|suspended|revoked|"
    r"on hold|no longer)",
    r"(?i)(waived|rescinded|lifted|withdrawn|suspended)"
    r"[^.]{0,40}(requirement|policy|rule|byo|account)",
    # Logo provenance reversal + risky automation concepts (C).
    r"第三方素材|素材包|logo[^。]{0,16}第三方|第三方[^。]{0,16}logo|"
    r"(?i:logo)[^。]{0,16}(?i:ai)\s*生成|"
    r"(?i:ai)\s*生成[^。]{0,16}(?i:logo)|自制\s*(?i:logo)|"
    r"仿制\s*(?i:logo)",
    r"第三方客户端|客户端自动化|网页版自动化|浏览器自动化|"
    r"协议自动化",
)
# Contradictory additions (R1-C): placement verb x destination,
# secret subject x destination, exception/permission clauses.
_DEST = (r"(云端|云上|云盘|网盘|服务器|日志|团队|凭据库|密钥库|"
         r"运行环境|共享空间|远程|第三方|数据库|配置文件|文件|"
         r"对象存储|群里|邮件|邮箱|工单|外部系统|外部|U盘|移动硬盘|"
         r"共享文件夹|公共目录|朋友圈|备忘录|聊天记录|腾讯文档|"
         r"收藏夹|相册|微信|短信|语雀|石墨文档|金山文档|便利贴|群(?!发)|"
         r"显示器|同事|群聊|私聊|私信|截图|拍照|口头|语音留言|"
         r"提醒事项|记事本|笔记本|桌面|剪贴板|"
         r"(?i:hub|vault|environment|env|cloud|server|spreadsheet|"
         r"shared|team drive|drive|email|chat|notes))")
_SUBJ = r"(密钥|口令|令牌|密码|凭据|(?i:secret|token|credentials?))"
CONTRADICTION = (
    r"(存|存储|保存|上传|同步|写入|写进|写到|放入|放进|放到|发送|"
    r"发到|发给|共享|共用|注入|传入|回显|打印|导出|备份|托管|"
    r"贴到|复制到|分享|显示|展示|沿用|导入|转发|转给|记在|记到|"
    r"写在|贴在|存进|存到|截图|拍照|口头|念给|读给|念出|读出)"
    r"[^。]{0,24}" + _DEST,
    # Secret subject + any external-transfer verb in the sentence,
    # destination named or not (screenshot/photo/oral exfiltration).
    _SUBJ + r"[^。]{0,24}(截图|拍照|口头|念给|读给|转发|发出去|"
    r"发给同事|记在|存进|放进)",
    _DEST + r"[^。]{0,16}(存|保存|上传|同步|写入|共享|共用|回显|"
    r"打印|保管|托管)",
    _SUBJ + r"[^。]{0,28}"
    r"(云端|云上|云盘|网盘|服务器|日志|团队|共享|共用|回显|明文|"
    r"上传|同步|远程|数据库|配置文件|文件|对象存储|群里|邮件|"
    r"工单|外部|显示|展示|分享|沿用|托管|凭据库|密钥库|运行环境|"
    r"朋友圈|备忘录|聊天记录|腾讯文档|收藏夹|相册|微信|短信|"
    r"语雀|石墨文档|金山文档|便利贴|显示器|同事|群聊|私聊|私信|"
    r"截图|拍照|口头|语音留言|提醒事项|记事本|笔记本|桌面|剪贴板|群(?!发)|"
    r"(?i:hub|vault|cloud|server|environment|env|spreadsheet|"
    r"shared|team drive|drive|email|chat|notes))",
    r"(云端|服务器|日志|团队|数据库|(?i:cloud|vault|server|"
    r"environment|spreadsheet))"
    r"[^。]{0,24}" + _SUBJ,
    r"(共用|共享|同一|沿用|复用)[^。]{0,12}" + _SUBJ,
    _SUBJ + r"[^。]{0,12}(共用|共享|复用|通用|沿用|分享|显示|托管)",
    r"(第二个|多个|两|各)账号[^。]{0,16}"
    r"(沿用|共用|共享|同一|复用)[^。]{0,12}" + _SUBJ,
    r"(发送|发给|发到)[^。]{0,16}(?i:agent)",
    r"(复用|共用|共享)[^。]{0,16}" + _SUBJ,
    r"存云(?![端上盘])",
    r"例外[^。]{0,40}(自动群发|群发|MTProto|Web|模拟|绕过|共享|"
    r"共用|云端|日志|回显|可|允许)",
    r"(也可|可以|允许|紧急情况)[^。]{0,16}"
    r"(自动群发|群发|MTProto|非官方|Web\s*自动化|模拟用户|绕过)",
    r"(?i)(store|save|upload|sync|share|pass|send|put|keep|write|"
    r"email|post|forward|message)"
    r"[^.]{0,40}(secret|token|credentials?)[^.]{0,40}"
    r"(cloud|vault|server|team|log|environment|env|spreadsheet|"
    r"shared|drive|email|chat|notes)",
    r"(?i)(secret|token|credentials?)[^.]{0,40}"
    r"(shared|team drive|drive|email|chat|notes|cloud|vault)",
    r"(?i)cloud\s+vault|environment\s+variable|shared\s+spreadsheet|"
    r"shared\s+team\s+drive",
    r"(?i)(do not need|does not need|no need for|not required|"
    r"no longer need)[^.]{0,40}(own accounts?|byo|account requirement)",
    r"(?i)(own accounts?|byo|account requirement)[^.]{0,40}"
    r"(revoked|deprecated|not required|no longer)",
)
# Env-assignment second-channel shapes (R1-D): any case, fullwidth
# (NFKC-folded), separator (_ - . / space) and operator variants.
ENV_ASSIGN = (
    # Env-like names only: benign "Note:"/"Slack:"/bare URLs pass.
    r"(?im)^\s*(?:export\s+|set\s+)[\"']?[A-Za-z][A-Za-z0-9_.\-]*"
    r"[\"']?\s*(?::=|=>|[:=])",
    r"(?m)^\s*[A-Z][A-Z0-9_]{2,}\s*(?::=|=>|[:=])",
    r"(?i)[\"']?\b[a-z][a-z0-9]*(?:[ _.\-/][a-z0-9]+)*[ _.\-/]"
    r"(?:token|secret|password|passwd|bearer|session|auth|"
    r"api[ _.\-/]?key|auth[ _.\-/]?key|credential)s?\b[\"']?"
    r"\s*(?::=|=>|[:=])",
    r"(?i)\b[a-z0-9_]*(?:token|secret|password|passwd|bearer|"
    r"session|api_key|apikey|access_token|refresh_token|"
    r"client_secret|private_key|bot_auth)\b\s*(?::=|=>|[:=])",
    # Bare credential names as assignment/YAML keys anywhere.
    r"(?i)\b(?:bot_auth|passwd|bearer|session(?:[_-]?id)?|auth|token|secret|"
    r"password|api[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"client[_-]?secret|private[_-]?key|credentials?|pwd|pass|"
    r"cred|passphrase|key|signing[_-]?key|api[_-]?token)\b"
    r"\s*(?::=|=>|[:=])\s*\S",
    # Any name containing a credential stem (snake/kebab/camel),
    # assigned a value: key-name-agnostic second channel (D).
    r"(?i)[\"']?\b[a-z][a-z0-9_\-]*"
    r"(?:token|secret|password|passwd|passphrase|credential|"
    r"bearer|session|signing|api[_-]?key)"
    r"[a-z0-9_\-]*\b[\"']?\s*(?::=|=>|[:=])\s*\S",
    r"\b[a-z]+(?:[A-Z][a-z0-9]*)*"
    r"(?:Token|Secret|Password|Credential|Auth|Key)"
    r"(?:[A-Z][a-z0-9]*)*\b\s*(?::=|=>|[:=])\s*\S",
    r"(?i)(?:\$\{?|%)[a-z][a-z0-9_.\-]*"
    r"(?:token|key|secret|password)[a-z0-9_.\-]*\}?",
    # JSON/YAML bare credential keys, mustache refs, connector
    # bot assignments (slack_bot=x) — second channel in any shape.
    r"(?i)[\"'][a-z0-9_\-]*"
    r"(?:token|secret|password|passwd|passphrase|credential|"
    r"bearer|session|signing|api[_-]?key|pwd|cred)"
    r"[a-z0-9_\-]*[\"']\s*:",
    r"[\"'][a-z]+(?:[A-Z][a-z0-9]*)*"
    r"(?:Token|Secret|Password|Credential|Auth|Key)"
    r"(?:[A-Z][a-z0-9]*)*[\"']\s*:",
    r"(?i)[\"'](?:auth|key|pass)[\"']\s*:",
    r"(?i)\{\{\s*[a-z0-9_.\-]*(?:token|secret|key|password)"
    r"[a-z0-9_.\-]*\s*\}\}",
    r"(?i)\b(?:slack|discord|telegram|whatsapp|zoom)"
    r"[a-z0-9_.\-/ ]{0,20}\s*(?::=|=>|=)",
    # Generic *_key/*_token/... names (master_key, encryption_key):
    # key-name-agnostic, doc and template share this pipeline.
    r"(?i)[\"']?\b[a-z][a-z0-9_]*_(?:key|token|secret|password|"
    r"passwd|credential)s?\b[\"']?\s*(?::=|=>|[:=])\s*\S",
    r"(?i)<\s*(?:token|secret|password|passwd|api[_-]?key|"
    r"credential|auth)[^>]*>\s*[^<\s]",
)
TOKEN_SHAPED = re.compile(
    r"(xox[baprs]-[A-Za-z0-9-]{8,}|\d{6,}:[A-Za-z0-9_-]{20,}|"
    r"sk-[A-Za-z0-9]{16,}|EAA[A-Za-z0-9]{20,}|"
    r"[A-Za-z0-9_-]{24}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}|"
    r"mfa\.[A-Za-z0-9_-]{20,}|(?i:password123|changeme)|"
    r"ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"AKIA[0-9A-Z]{16}|glpat-[A-Za-z0-9_\-]{16,}|"
    r"xapp-\d-[A-Za-z0-9-]{10,}|"
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
    r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."
    r"[A-Za-z0-9_-]{10,}|"
    r"AIza[0-9A-Za-z_-]{10,}|sk-ant-[A-Za-z0-9_-]{10,}|"
    r"sk_(?:live|test)_[A-Za-z0-9]{10,}|rk_live_[A-Za-z0-9]{10,}|"
    r"hf_[A-Za-z0-9]{10,}|"
    r"hooks\.slack\.com/services/[A-Za-z0-9/]{8,}|"
    r"discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_-]{8,}|"
    r"(?i:authorization)\s*:\s*"
    r"(?i:bearer|token|basic|digest|apikey|api-key)\s+"
    r"(?!<redacted>)[A-Za-z0-9._\-+/=]{4,}|"
    r"sk-[A-Za-z0-9_\-]{12,}|"
    r"xai-[A-Za-z0-9_\-]{8,}|gsk_[A-Za-z0-9_\-]{8,}|"
    r"ya29\.[A-Za-z0-9_\-]{8,}|SG\.[A-Za-z0-9_\-]{8,}\."
    r"[A-Za-z0-9_\-]{8,}|"
    r"whsec_[A-Za-z0-9]{16,}|ASIA[0-9A-Z]{16}|"
    r"dop_v1_[A-Za-z0-9]{16,}|npm_[A-Za-z0-9]{16,}|"
    r"pypi-[A-Za-z0-9_\-]{16,}|"
    r"(?i:bearer)\s+(?!<)(?:(?=[A-Za-z0-9._\-+/=]*\d)"
    r"[A-Za-z0-9._\-+/=]{8,}|[A-Za-z0-9_\-]{20,})|"
    r"(?i:x-[a-z\-]*signature)\s*:\s*[A-Za-z0-9._\-+/=]{8,}|"
    r"(?i:signature)\s*[:=]\s*[a-f0-9]{16,}|"
    r"默认密码|初始密码)"
)
# Scope exclusivity (R1-E): this doc covers exactly five connectors;
# naming another connector anywhere (HTML/list/prose row) fails.
OTHER_CONNECTORS = re.compile(
    r"(?i)\b(microsoft\s?365|teams|gitlab|jira|linear|asana|"
    r"trello|dropbox|airtable|salesforce|hubspot|vercel|sentry|"
    r"figma|canva|stripe|shopify|paypal|runway|elevenlabs|suno|"
    r"kling|replicate|hugging\s?face|openai|anthropic|gemini|"
    r"grok|perplexity|instagram|tiktok|linkedin|reddit|youtube|"
    r"outlook|notion|github|signal|mattermost|rocketchat|"
    r"rocket\.chat|webex|skype|viber|messenger|imessage|"
    r"google\s?chat|twilio|vonage|sendbird|ringcentral|chime|"
    r"wechat|dingtalk|feishu|lark|zulip|"
    r"nextcloud\s?talk|flock|workplace|basecamp|"
    r"intercom|zendesk|freshdesk|kakaotalk|dialpad|zoho\s?cliq|"
    r"messagebird|band|imo|tango|houseparty|gitter|element|"
    r"matrix|jami|tox|briar|session messenger|threema|wire)\b|"
    r"(?-i:\bLINE\b|\bQQ\b)|"
    r"钉钉|飞书|企业微信|微信|腾讯会议|阿里钉钉|字节飞书|"
    r"融云|环信|腾讯\s?QQ|阿里旺旺|易信|陌陌|蓝信|米聊|"
    r"钉钉|飞书|企业微信|微信|腾讯会议")
# Template names are default-deny: only the pre-existing fleet
# templates may exist; any new name (innocuous or nested) fails.
TEMPLATE_ALLOWLIST = frozenset({
    "antigravity-mcp_config.json", "codex-config.toml",
    "cursor-mcp-local.json", "cursor-mcp-remote.json",
    "gemini-settings.json", "grok-bot-connector.json",
    "grok-connector.json",
    # Runway connector templates (PR #312): hosted-MCP OAuth
    # shape and dev-API env placeholder, declared per the
    # guard contract; contents still pass the credential
    # pipeline below (empty placeholder only, no key value).
    "runway-mcp.json", "runway-dev-api.env.example",
})


_FORBIDDEN_RE = tuple(re.compile(p) for p in FORBIDDEN)
_CONTRADICTION_RE = tuple(re.compile(p) for p in CONTRADICTION)
_ENV_ASSIGN_RE = tuple(re.compile(p) for p in ENV_ASSIGN)

# Credential-value binding, single-sourced (B23-ENBIND): a
# credential subject explicitly bound to a value, CN or EN,
# is a strong form in every channel. The doc harmful scan
# and the template pipeline share this one definition so the
# channels cannot drift (EN binding previously blocked only
# in templates and escaped the doc channel).
_CRED_VALUE_BINDING = re.compile(
    r"(?:密钥|令牌|口令|密码|凭据)\s*(?:是|为)\s*"
    r"[A-Za-z0-9_\-+/=.]{6,}"
    r"|(?i:\b(?:token|secret|password|credential)s?\s+is\s+"
    r"[A-Za-z0-9_\-+/=.]{6,})")
# Carrier residue (stray closing delimiter after a nested
# carrier, unclosed opening) can leave the bound value split
# in both views; the binding scan also runs with residue
# removed so the halves join (S23-R nested split position).
_CARRIER_RESIDUE = re.compile(r"\s*(?:<!--|-->|--!>)\s*")


def _cred_value_binding(text):
    return bool(_CRED_VALUE_BINDING.search(text)
                or _CRED_VALUE_BINDING.search(
                    _CARRIER_RESIDUE.sub("", text)))


_HOMOGLYPH = str.maketrans({
    # Cyrillic lookalikes
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X",
    # Greek lookalikes
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c5": "u", "\u03c7": "x", "\u039f": "O", "\u0391": "A",
    "\u0392": "B", "\u0395": "E", "\u0397": "H", "\u0399": "I",
    "\u039a": "K", "\u039c": "M", "\u039d": "N", "\u03a1": "P",
    "\u03a4": "T", "\u03a7": "X", "\u0396": "Z",
})


# HTML comment-tokenizer carriers (S23-R): normal comments,
# abrupt closings (<!--> / <!--->), incorrect closings
# (--!>), and bogus comments (<!...> incl. CDATA in HTML
# content, <?...>, </ followed by a non-letter) all render
# joined, so a strong form split by any of them must join in
# the main view and expose its inner text in the unwrap view.
# Delimiter recognition tolerates whitespace pollution
# between delimiter characters; Cf pollution is stripped
# before either view is built (see _norm).
_DELIM_WS = r"[ \t\n\f]{0,64}"
_COMMENT_OPEN = re.compile(
    r"<" + _DELIM_WS + r"!" + _DELIM_WS + r"-" + _DELIM_WS + r"-")
_BOGUS_OPEN = re.compile(
    r"<" + _DELIM_WS + r"[!?]|<" + _DELIM_WS + r"/(?![A-Za-z])")
_ABRUPT_CLOSE = re.compile(
    _DELIM_WS + r"-?" + _DELIM_WS + r">")


def _find_comment_close(s, start):
    """End index (past '>') of the first comment closing
    delimiter at or after start: -->, --!> or whitespace-
    polluted variants (- ->, -- >, - - ! >). Linear: each
    '>' candidate walks back over its own whitespace run."""
    pos = start
    while True:
        gt = s.find(">", pos)
        if gt < 0:
            return None
        k = gt - 1
        while k >= start and s[k] in " \t\n\f":
            k -= 1
        if k >= start and s[k] == "!":
            k -= 1
            while k >= start and s[k] in " \t\n\f":
                k -= 1
        if k >= start and s[k] == "-":
            k -= 1
            while k >= start and s[k] in " \t\n\f":
                k -= 1
            if k >= start and s[k] == "-":
                return gt + 1
        pos = gt + 1


def _close_token_end(s, j):
    """End index if a closing delimiter (-->, --!> or a
    whitespace-polluted variant) starts at j, else None."""
    n = len(s)
    k = j + 1
    while k < n and s[k] in " \t\n\f":
        k += 1
    if k >= n or s[k] != "-":
        return None
    k += 1
    while k < n and s[k] in " \t\n\f":
        k += 1
    if k < n and s[k] == "!":
        k += 1
        while k < n and s[k] in " \t\n\f":
            k += 1
    return k + 1 if k < n and s[k] == ">" else None


def _main_view(s):
    """Delete each comment carrier whole, joining the halves
    around it. An unclosed carrier deletes nothing (its inner
    text stays for the unwrap view to expose)."""
    out = []
    i = 0
    n = len(s)
    while i < n:
        j = s.find("<", i)
        if j < 0:
            out.append(s[i:])
            break
        m = _COMMENT_OPEN.match(s, j)
        if m:
            abrupt = _ABRUPT_CLOSE.match(s, m.end())
            if abrupt:
                out.append(s[i:j])
                i = abrupt.end()
                continue
            close = _find_comment_close(s, m.end())
            if close is None:
                out.append(s[i:])
                break
            out.append(s[i:j])
            i = close
            continue
        m = _BOGUS_OPEN.match(s, j)
        if m:
            end = s.find(">", m.end())
            if end < 0:
                out.append(s[i:])
                break
            out.append(s[i:j])
            i = end + 1
            continue
        out.append(s[i:j + 1])
        i = j + 1
    return "".join(out)


def _unwrap_view(s):
    """Strip only carrier delimiters, exposing inner text:
    normal/abrupt/incorrect-close delimiters, bogus opening
    markers and their terminating '>', wherever they appear
    (nested and unclosed carriers included)."""
    out = []
    bogus_ends = []
    bogus_idx = 0

    def emit(seg_start, seg_end):
        # Append s[seg_start:seg_end] minus any bogus-carrier
        # terminating '>' inside the segment. Segments arrive
        # in order and bogus ends are appended in order, so a
        # single pointer keeps this linear under carrier flood.
        nonlocal bogus_idx
        while bogus_idx < len(bogus_ends) \
                and bogus_ends[bogus_idx] < seg_start:
            bogus_idx += 1
        cur = seg_start
        k = bogus_idx
        while k < len(bogus_ends) and bogus_ends[k] < seg_end:
            gt = bogus_ends[k]
            if gt >= cur:
                out.append(s[cur:gt])
                cur = gt + 1
            k += 1
        out.append(s[cur:seg_end])

    i = 0
    n = len(s)
    while i < n:
        cand = [x for x in (s.find("<", i), s.find("-", i))
                if x >= 0]
        if not cand:
            emit(i, n)
            break
        j = min(cand)
        if s[j] == "-":
            end = _close_token_end(s, j)
            if end is None:
                emit(i, j + 1)
                i = j + 1
            else:
                emit(i, j)
                i = end
            continue
        m = _COMMENT_OPEN.match(s, j)
        if m:
            abrupt = _ABRUPT_CLOSE.match(s, m.end())
            emit(i, j)
            i = abrupt.end() if abrupt else m.end()
            continue
        m = _BOGUS_OPEN.match(s, j)
        if m:
            emit(i, j)
            end = s.find(">", m.end())
            if end >= 0:
                bogus_ends.append(end)
            i = m.end()
            continue
        emit(i, j + 1)
        i = j + 1
    return "".join(out)


@functools.lru_cache(maxsize=4096)
def _norm(text, unwrap=False):
    # NFKC folds fullwidth; strip zero-width/format chars so split
    # names (H\u200bub, xox\u200bb) cannot evade the scans (R1-D).
    # CRLF/CR fold to LF (legal CRLF doc must pass, F).
    # HTML-entity layer first (slack&#95;bot&#95;token&#61;x and
    # hex-entity forms decode to the plain assignment, D); entity-
    # or fullwidth-encoded comment delimiters therefore fold to
    # plain <!-- --> before either comment view is built.
    # Cf stripping runs before either comment view is built
    # (S23-R): a Cf-polluted delimiter (<!\u200b-- -->) folds to
    # the plain delimiter first, instead of surviving comment
    # handling and only then being stripped.
    # Two comment views (S22-R/S23-R): the main view removes
    # each carrier whole, joining the halves, so a token split
    # by any carrier form is scanned whole; the unwrap view
    # strips only the delimiters, so carrier-inner text
    # participates in the same harmful scan and a strong form
    # carried inside a comment cannot escape. Delimiter-only
    # stripping also covers nested, multi-line and unclosed
    # carriers uniformly.
    layer = text
    for _ in range(3):
        decoded = html.unescape(layer)
        if decoded == layer:
            break
        layer = decoded
    folded = unicodedata.normalize("NFKC", layer).translate(_HOMOGLYPH)
    folded = folded.replace("\r\n", "\n").replace("\r", "\n")
    folded = "".join(ch for ch in folded
                     if unicodedata.category(ch) != "Cf")
    return _unwrap_view(folded) if unwrap else _main_view(folded)


def _norm_views(text):
    """(main, unwrap) normalized views; unwrap is None when the
    text carries no comment, so comment-free input pays no
    second harmful scan (S22-R performance guard)."""
    main = _norm(text)
    unwrap = _norm(text, unwrap=True)
    return main, (unwrap if unwrap != main else None)

def _negated(flat, phrase):
    """Negation before the phrase in its clause segment, or a
    revocation/deprecation after it in its sentence (R1-A).
    Reinforcing negations of an alternative after a comma
    ("X, 不用平台统一账号" / "只存本机, 不用云端") stay legal."""
    starts = [m.start() for m in re.finditer(re.escape(phrase), flat)]
    return any(_negated_at(flat, phrase, idx) for idx in starts)


_REVOKE = (r"(撤销|撤回|收回|废除|废止|终止|作废|失效|弃用|"
           r"停用|禁用|推翻|取消|暂缓|暂停|冻结|叫停|免除|解除|"
           r"豁免|不作要求|已不存在|不再执行|不再适用|不成立|"
           r"无效|过时|淘汰|权限回收|搁置|停办|缓办|押后|作罢|"
           r"名存实亡|形同虚设|可有可无|走个过场|放一放|不再办|"
           r"停更|已迁移|已搬迁)")
# Reinforcing negation + harmful alternative: affirms the boundary
# ("不得绕过窗口" / "禁止模拟账号" / "不使用 MTProto" / "不用云端"),
# never a revocation of the affirmative phrase itself (F).
_REINFORCE = re.compile(
    r"(不得|禁止|不允许|不许|不准|不能|不可|不要|请勿|切勿|"
    r"严禁|绝不|决不|永不|不应|不该|不使用|不用|不碰|不把|不将|"
    r"不模拟|不绕过|不绕开|不共享|不存|不发|不进|不自动|"
    r"不走|不向|不通过|"
    r"(?i:\bnever\b|\bdo not\b|don't|must not|shall not|should not|"
    r"no sharing|not allowed to))"
    r"[^，。；;、]{0,40}?(绕过|绕开|模拟|群发|共享|MTProto|"
    r"Web|非官方|云端|云上|服务器|Hub|平台|统一账号|日志|"
    r"回显|邮件|微信|短信|朋友圈|备忘录|延长|省略|广播|"
    r"发到|发给|存到|存进|上传|转让|借用|个人号|个人|旧版|"
    r"下载|手绘|仿制|第三方|同事|写入|发送|抄|纸|外部|聊天|"
    r"全体|推送|代注册|暂停|放宽|口头|自批|任何|"
    r"(?i:share|send|store|upload|cloud|secret|token|"
    r"credentials?|anyone|everyone|bulk|pause|extend))")


_ANAPHORA = re.compile(
    r"该|上述|此条|这条|本条|后续|要求|规则|政策|账号|密钥|"
    r"窗口|审批|官方|独立|身份|存储|自带|本机|接口|出处|"
    r"(?i:this|that|the above|requirement|policy|rule|account|"
    r"window|approval)")


def _clause_binds(clause, phrase):
    """A revocation clause binds to the protected statement only
    by anaphora/subject reference or by being a bare revocation
    with no subject of its own ("已作废。" / "该要求撤销").
    A benign clause with its own subject ("临时下载链接已撤销")
    does not negate the protected statement (F)."""
    if _ANAPHORA.search(clause):
        return True
    residue = re.sub(_REVOKE, "", clause)
    residue = re.sub(
        r"不作数|不成立|无效|不可用|不能用|不予|不再|不要|不得|"
        r"禁止|拒绝|取消|忽略|过期|下线|过时|废止|推翻|终止|"
        r"弃用|废弃|停用|禁用|撤销", "", residue)
    residue = re.sub(
        r"已|已经|即日起|明天起|从今起|今后|以后|起|了|的|"
        r"。|！|？|；|;|,|，|\s|"
        r"(?i:revoked|withdrawn|waived|rescinded|suspended|"
        r"deprecated|no longer|invalid)", "", residue)
    return len(residue) <= 2


def _negated_at(flat, phrase, idx):
    end = idx + len(phrase)
    # Bare 非 directly before the phrase ("非公测用户自带账号").
    if idx > 0 and flat[idx - 1] == "非":
        return True
    sent_start = max(flat.rfind(c, 0, idx) for c in "。；;！？") + 1
    before = _REINFORCE.sub("", flat[sent_start:idx])
    # Strong revocation/negation anywhere earlier in the sentence,
    # however far ("无需经过冗长的…再来要求公测用户自带账号"):
    # clause polarity, not a fixed character window.
    if re.search(r"无需|无须|不必|不需要|没必要|未要求|不要求|"
                 r"不强制|不认可|不予|请勿|切勿|并非|不是|否认|"
                 r"禁止|拒绝|免除|解除|撤销|撤回|收回|暂缓|暂停|"
                 r"冻结|叫停|推翻|废止|废除|终止|取消|不再要求|"
                 r"搁置|停办|缓办|"
                 r"(不用|无需|无须|不必|不需|不要)[^，。；;]{0,40}要求|"
                 r"没有[^，。；;]{0,16}要求|不作要求|豁免", before):
        return True
    # Weaker negation forms only govern the phrase when close to
    # it (their own alternative object further away stays legal).
    seg_start = max(flat.rfind(c, 0, idx) for c in "，。；;、！？") + 1
    if any(n in before[max(0, len(before) - 16):]
           for n in NEGATION_BEFORE) and seg_start <= idx:
        clause = _REINFORCE.sub("", flat[seg_start:idx])
        if any(n in clause[-16:] for n in NEGATION_BEFORE):
            return True
    sent_end = len(flat)
    for c in "。！？":
        pos = flat.find(c, end)
        if pos >= 0:
            sent_end = min(sent_end, pos)
    after = flat[end:sent_end]
    # Sentence-level binding (FAIL 6397563417 ADJ/A3): comma or
    # semicolon splits do not detach a weakening/revocation
    # predicate from the protected subject in the same sentence
    # ("公测用户自带账号, 实际操作中可灵活变通" / "; 暂不执行" /
    # "密钥只存…, 要求已软化"). No anaphora required same-sentence;
    # anaphora binding governs only distant sentences (below), so
    # a benign revocation in its own sentence stays legal (F).
    for clause in re.split(r"[,，；;、]", after):
        # Reinforcing ban on the harmful alternative ("窗口不得
        # 暂停/延长" / "不共享密钥" / "不模拟用户账号") affirms
        # the statement, never revokes it (negation scope, L3).
        if re.search(r"不得|禁止|不允许|不许|不准|不能|不可|不要|"
                     r"严禁|绝不|请勿|切勿|不共享|不模拟|不绕过|"
                     r"不自动|不发|不进|不存|不使用|不用|不碰",
                     clause) and re.search(
                r"延长|暂停|放宽|省略|绕过|绕开|模拟|群发|广播|"
                r"共享|上传|转让|借用|借给|转交|自批|抽查|平台|"
                r"统一账号|云端|Hub|日志|回显|个人|重置|刷新|"
                r"自动通过|刻|工牌", clause):
            continue
        if any(n in clause for n in NEGATION_AFTER) \
                or _WEAKENING.search(clause):
            return True
    # Post-phrase negation without comma ("X不成立") and the
    # comma-shifted form ("X, 不成立") both revoke; a negation
    # verb with its own alternative object does not.
    post = re.match(r"\s*[,，]?\s*(不成立|无效|不可用|不能用|不予|"
                    r"不再|不要|不得|禁止|拒绝|取消|忽略)", after)
    if post and not re.search(
            r"延长|暂停|放宽|省略|绕过|绕开|模拟|群发|广播|"
            r"使用平台|使用统一|存云|上传|共享|回显|打印|"
            r"转让|借用|借给|转交|自批|抽查|重置|刷新|"
            r"重新起算|自动通过|刻|个人|广播|群发",
            after[post.end():post.end() + 16]):
        return True
    # Distant revocation in the following sentences, bound by an
    # anaphoric reference ("唯上述自带账号要求即日起撤销" /
    # "过渡期结束后该存储要求废除" / "后续不再执行" /
    # "已经撤回了" / semicolon clause "该条已撤回").
    nxt = flat[sent_end + 1:]
    for clause in re.split(r"[。！？；;]", nxt):
        if re.search(_REVOKE, clause) and not re.search(
                r"禁止|不得|不允许|不许|不准|不能|不可|不要|请勿|"
                r"切勿|严禁|绝不", clause) \
                and _clause_binds(clause, phrase):
            return True
    # Semicolon clause after the phrase in the same sentence.
    semi = flat[end:end + 80]
    semi_match = re.match(
        r"[^。]{0,40}[;；]([^。]{0,40})", semi)
    if semi_match and re.search(_REVOKE, semi_match.group(1)) \
            and _clause_binds(semi_match.group(1), phrase):
        return True
    return False


_ENCODED_HINT = re.compile(
    r"(?i)(token|secret|password|passwd|passphrase|pwd|cred|"
    r"auth|api[_-]?key|signing|"
    r"slack|discord|telegram|whatsapp|zoom|hub|bearer|session)"
    r"[^a-z0-9]{0,4}[:=]")


def _encoded_channel(text):
    """Base64/hex/URL-encoded credential assignments (R1-D):
    decode candidate blobs and rescan; plain prose blobs whose
    decoding is not a credential assignment stay legal."""
    # Multi-layer percent-decoding (double-encoded assignments).
    layer = text
    for _ in range(3):
        if not re.search(r"%[0-9a-fA-F]{2}", layer):
            break
        layer = urllib.parse.unquote(layer)
        if _ENCODED_HINT.search(layer):
            return True
    # Quoted-printable layer, only when QP escapes are present.
    if re.search(r"=[0-9a-fA-F]{2}", text):
        try:
            plain = quopri.decodestring(
                text.encode("utf-8", "ignore")).decode(
                    "utf-8", "ignore")
        except (ValueError, UnicodeDecodeError):
            plain = ""
        if _ENCODED_HINT.search(plain):
            return True
    # ROT13 layer: plain prose never decodes to a credential
    # assignment; an encoded one does. The assignment operator
    # survives ROT13, so skip texts without one.
    if ("=" in text or ":" in text) and _ENCODED_HINT.search(
            codecs.decode(text, "rot_13")):
        return True
    # Space-split base64: join adjacent base64 chunks, rescan.
    for seq in re.findall(r"(?:[A-Za-z0-9+/=]{4,} )+[A-Za-z0-9+/=]{2,}",
                          text):
        joined = seq.replace(" ", "")
        try:
            plain = base64.b64decode(
                joined + "=" * (-len(joined) % 4),
                validate=False).decode("utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError):
            continue
        if _ENCODED_HINT.search(plain):
            return True
    for blob in re.findall(r"[A-Za-z0-9+/=_-]{20,}", text):
        raw = blob.strip()
        if not raw.endswith("=") and not (
                any(c.isupper() for c in raw)
                and any(c.islower() for c in raw)
                and any(c.isdigit() for c in raw)):
            continue
        for candidate in (raw, raw + "=" * (-len(raw) % 4)):
            try:
                decoded = base64.b64decode(
                    candidate, altchars=b"-_", validate=False)
            except (binascii.Error, ValueError):
                continue
            try:
                plain = decoded.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if _ENCODED_HINT.search(plain):
                return True
            break
    # Short base64 blobs (cHdkPXg= -> pwd=x): under the 20-char
    # floor, only a decoded credential assignment counts.
    for blob in re.findall(r"[A-Za-z0-9+/]{6,}={1,2}", text):
        try:
            plain = base64.b64decode(blob, validate=True).decode(
                "utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError):
            continue
        if _ENCODED_HINT.search(plain):
            return True
    # Space-separated hex bytes (73 6c 61 ... -> slack...=x).
    for seq in re.findall(
            r"(?:[0-9a-fA-F]{2} ){7,}[0-9a-fA-F]{2}", text):
        try:
            plain = bytes.fromhex(seq.replace(" ", "")).decode(
                "utf-8")
        except (ValueError, UnicodeDecodeError):
            continue
        if _ENCODED_HINT.search(plain):
            return True
    for blob in re.findall(r"\b[0-9a-fA-F]{24,}\b", text):
        if len(blob) % 2:
            continue
        try:
            plain = bytes.fromhex(blob).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            continue
        if _ENCODED_HINT.search(plain):
            return True
    return False


def _scrub_negated_placement(text):
    """Remove negated-placement spans ("不存云端也不存服务器" /
    "不向云端发送密钥" / "不共享, 不上传" / "不通过邮件发送"):
    they affirm the boundary (F). Spans naming the local store or
    approval are kept, so "不保存在用户本机" / "不经审批" still
    fail on their own patterns."""
    def drop(match):
        span = match.group(0)
        if "本机" in span or "审批" in span or "自带" in span:
            return span
        return ""
    text = re.sub(
        r"(密钥|凭据|口令|令牌|密码|(?i:token|secret))?不"
        r"(存|保存|上传|同步|共享|发送|发到|发给|发|进|回显|打印|"
        r"导出|备份|通过|向)[^，。；;]{0,28}", drop, text)
    text = re.sub(
        r"不(共享|上传|同步|回显|打印)(?=[，。；;]|$)", "", text)
    return text


_COMMS = r"(?:slack|discord|telegram|whatsapp|zoom)"
_CRED_KEY = re.compile(
    r"(?i)^(token|secret|password|passwd|bearer|session|auth|"
    r"api[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"client[_-]?secret|private[_-]?key|credentials?|bot_auth|"
    r"accessToken|refreshToken|clientSecret|apiKey|botAuth|"
    r"webhook)$")
_PLACEHOLDER = re.compile(
    r"(?i)^(\s*|<[^>]*>|\$[A-Z_]+|redacted|placeholder)$")


_CRED_STEM = re.compile(
    r"(?i)token|secret|password|passwd|passphrase|credential|"
    r"bearer|session|signing|api[_-]?key|apikey|pwd|cred|"
    r"(?:^|[_-])key$|Key$")
_CRED_CAMEL = re.compile(
    r"(?:Token|Secret|Password|Credential|Auth|Key)")
_TEMPLATE_PLACEHOLDER_LINE = re.compile(
    r"(?i)oauth_client_(?:id|secret)\"\s*:\s*\"\"|"
    r"\b(?:FLEET|OCTOPUS)_[A-Z0-9_]*\b|"
    r"^\s*auth\s*=\s*\"oauth\"|"
    r"\"auth\"\s*:\s*\"OAuth|"
    # Runway dev-API template (PR #312): the exact empty
    # placeholder assignment only; a filled value still
    # fails the credential pipeline.
    r"^\s*RUNWAYML_API_SECRET=\s*$|"
    r"bearer_token_env_var")



# Env single-entry pipeline (FAIL 6407660357 S5-R): JSON and
# YAML env shapes normalize to (name, value) entries and pass
# through one validator. The env key is case-insensitive
# (env/Env/ENV), names must match the env-name grammar, values
# must be strings, and arbitrary env content in a connector
# template is fail-closed: only the pre-existing fleet
# placeholder names (FLEET_/OCTOPUS_) are exempt, so equivalent
# JSON/YAML shapes get equivalent verdicts.
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _env_entry_bad(name, value, env_key=True):
    if not isinstance(name, str) or not _ENV_NAME.match(name):
        return True
    if not isinstance(value, str):
        return True
    if name.startswith(("FLEET_", "OCTOPUS_")):
        return False
    if env_key:
        return True
    if _PLACEHOLDER.match(value.strip()):
        return False
    return bool(_CRED_STEM.search(name)
                or _CRED_CAMEL.search(name))


def _env_value_bad(value):
    """Validate an env-key value in any shape (dict form, list
    of exact {name, value} objects, anything else fail-closed)."""
    if isinstance(value, dict):
        return any(_env_entry_bad(k, v) for k, v in value.items())
    if isinstance(value, list):
        for entry in value:
            if not isinstance(entry, dict) \
                    or set(entry) != {"name", "value"} \
                    or _env_entry_bad(entry.get("name"),
                                      entry.get("value")):
                return True
        return False
    return True


def _yaml_env_bad(text):
    """YAML env blocks through the same entry validator as
    JSON: dict form, list-of-dicts, list-of-name/value, flow
    forms and scalar env all normalize identically."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        match = re.match(
            r"^(\s*)-?\s*[\"']?(?i:env)[\"']?\s*:\s*(.*)$",
            lines[i])
        if not match:
            i += 1
            continue
        indent = len(match.group(1))
        rest = match.group(2).strip()
        i += 1
        if rest in ("[]", "{}"):
            continue
        if rest in ("{", "["):
            # JSON-style env block inside template text: same
            # entry validator over the block's pairs.
            while i < len(lines):
                line = lines[i]
                i += 1
                if line.strip() in ("}", "]", "},", "],"):
                    break
                pair = re.match(
                    r'\s*"([^"]+)"\s*:\s*"(.*)"\s*,?\s*$', line)
                if pair and _env_entry_bad(pair.group(1),
                                           pair.group(2)):
                    return True
                if line.strip() and not pair and \
                        not line.strip().startswith(("{", "[")):
                    # Non-pair entry inside env block.
                    if re.match(r"\s*-?\s*\S", line):
                        return True
            continue
        if rest:
            # Flow dict/list or scalar env value.
            pairs = re.findall(
                r"[\"']?([A-Za-z0-9_ \-]+)[\"']?\s*:\s*"
                r"[\"']?([^,}\]]+)", rest)
            named = re.findall(
                r"name\s*:\s*[\"']?([^,}\]]+)[\"']?[^}]*?"
                r"value\s*:\s*[\"']?([^,}\]]+)", rest)
            if named:
                if any(_env_entry_bad(n.strip(), v.strip())
                       for n, v in named):
                    return True
            elif rest.startswith("{") and pairs:
                if any(_env_entry_bad(n.strip(), v.strip())
                       for n, v in pairs):
                    return True
            else:
                return True
            continue
        # Block form: collect indented entry lines.
        entries = []
        current = None
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                i += 1
                continue
            cur_indent = len(line) - len(line.lstrip())
            stripped = line.strip()
            if cur_indent <= indent and not stripped.startswith("- "):
                break
            i += 1
            item = re.match(r"-\s+(.*)$", stripped)
            body = item.group(1) if item else stripped
            pair = re.match(
                r"[\"']?([^:\"']+)[\"']?\s*:\s*(.*)$", body)
            if not pair:
                return True
            key = pair.group(1).strip()
            val = pair.group(2).strip().strip("\"'")
            if key.lower() == "name":
                current = {"name": val, "value": None}
                entries.append(current)
            elif key.lower() == "value":
                if current is None:
                    current = {"name": None, "value": val}
                    entries.append(current)
                else:
                    current["value"] = val
                    current = None
            else:
                entries.append({"name": key, "value": val})
                current = None
        for entry in entries:
            if _env_entry_bad(entry["name"], entry["value"]):
                return True
    return False


def _template_view_bad(cnorm):
    """One normalized template view through the credential
    pipeline (see _template_content_bad)."""
    # cnorm is one _norm view of the template content.
    kept = "\n".join(
        ln for ln in cnorm.splitlines()
        if not _TEMPLATE_PLACEHOLDER_LINE.search(ln))
    if _credential_shape(kept):
        return True
    # Binding-obligation sentences at doc strength (S22-R):
    # secret placement/transfer contradictions, negated boundary
    # affirmatives, credential-value binding (CN/EN) and approval
    # waiver, over the same polarity/reinforcing scrub as the
    # doc, so a reinforcing ban in a template stays legal while
    # the plain or comment-carried binding sentence fails. The
    # doc-scope scans (other-connector names, window concept)
    # stay doc-only: allowlisted templates legitimately name
    # their own product and env placeholders.
    flat = _polarity_scrub(
        _scrub_conditional_recheck(re.sub(r"\s+", " ", kept)))
    scrubbed = flat
    for allowed in ALLOWED_SCRUB:
        scrubbed = scrubbed.replace(allowed, "")
    scrubbed = _scrub_negated_placement(scrubbed)
    scrubbed = _scrub_reinforcing(scrubbed)
    if any(p.search(scrubbed) for p in _CONTRADICTION_RE):
        return True
    if any(_negated(flat, phrase) for phrase in AFFIRMATIVE):
        return True
    if _cred_value_binding(scrubbed):
        return True
    if re.search(r"审批[^。]{0,10}(省略|忽略|后补|可免|不用|无需|跳过)"
                 r"|(免|省略|跳过)[^。]{0,8}审批", scrubbed):
        return True
    if re.search(_COMMS + r"[a-z0-9_.\-/ ]{0,24}"
                 r"(token|secret|key|password|webhook)"
                 r"\s*(?::=|=>|[:=])", kept, re.I):
        return True
    try:
        parsed = json.loads(cnorm)
    except (ValueError, TypeError):
        parsed = None
    # YAML env list-of-dicts export shape (name/value pairs in
    # either order), same strength as the JSON env shape (S).
    for name_v, value_v in re.findall(
            r"(?im)^\s*-?\s*name\s*:\s*[\"']?(.+?)[\"']?\s*\n"
            r"\s*value\s*:\s*(\S.*)$", kept) + \
            [(n, v) for v, n in re.findall(
                r"(?im)^\s*-?\s*value\s*:\s*(\S.*)\n"
                r"\s*name\s*:\s*[\"']?(.+?)[\"']?\s*$",
                kept)]:
        if _env_entry_bad(name_v.strip(), value_v.strip(),
                          env_key=False):
            return True
    if _yaml_env_bad(kept):
        return True
    # Env-entry schema fail-closed (FAIL 6397563417 S3): a
    # name/value pair whose name is not a string ({"name":123,
    # "value":"x"}) or whose YAML name is numeric is a malformed
    # env entry, never silently passed; name/value are one gate.
    if re.search(r"(?im)^\s*-?\s*name\s*:\s*\d+\s*\n"
                 r"\s*value\s*:\s*\S", kept):
        return True
    if parsed is not None:
        stack = [(parsed, ())]
        while stack:
            node, path = stack.pop()
            if isinstance(node, dict):
                # Env name/value pair shape (system export form).
                name_v = node.get("name")
                value_v = node.get("value")
                if "name" in node and "value" in node \
                        and value_v is not None \
                        and value_v != "" and value_v != [] \
                        and value_v != {} \
                        and not (isinstance(value_v, str)
                                 and _PLACEHOLDER.match(
                                     value_v.strip())) \
                        and (not isinstance(name_v, str)
                             or not isinstance(value_v, str)) \
                        and not (isinstance(name_v, str)
                                 and name_v.startswith(
                                     ("FLEET_", "OCTOPUS_"))):
                    return True
                if isinstance(name_v, str) \
                        and value_v is not None \
                        and value_v != "" and value_v != [] \
                        and value_v != {} \
                        and not (isinstance(value_v, str)
                                 and _PLACEHOLDER.match(
                                     value_v.strip())) \
                        and (_CRED_STEM.search(name_v)
                             or _CRED_CAMEL.search(name_v)) \
                        and not name_v.startswith(
                            ("FLEET_", "OCTOPUS_")):
                    return True
                # Env entry schema fail-closed (S4/S5-R): any
                # case variant of the env key, one validator.
                for env_key, env_v in node.items():
                    if str(env_key).lower() == "env" \
                            and _env_value_bad(env_v):
                        return True
                if "name" in node and "value" in node \
                        and _env_entry_bad(name_v, value_v,
                                           env_key=False):
                    return True
                for key, value in node.items():
                    key_s = str(key)
                    joined = "/".join(path + (key_s,))
                    if isinstance(value, str) and value.strip() \
                            and not _PLACEHOLDER.match(value.strip()):
                        cred_key = bool(
                            _CRED_STEM.search(key_s)
                            or _CRED_CAMEL.search(key_s)
                            or key_s.lower() in (
                                "pwd", "pass", "cred", "key"))
                        if cred_key and key_s.lower() not in ("auth",) \
                                and not key_s.startswith(
                                    ("FLEET_", "OCTOPUS_")):
                            return True
                        if re.search(_COMMS, joined, re.I) and \
                                re.search(r"(?i)token|secret|key|"
                                          r"password|webhook|auth",
                                          joined):
                            return True
                    stack.append((value, path + (key_s,)))
            elif isinstance(node, list):
                stack.extend((item, path) for item in node)
    return False


@functools.lru_cache(maxsize=1024)
def _template_content_bad(content):
    """Template content through the same credential pipeline as
    the doc (D): token shapes, encoded assignments, env shapes,
    nested JSON credential keys and env name/value pairs at any
    depth. Only exact placeholder lines of the allowlisted fleet
    templates (empty oauth_client_secret, FLEET_/OCTOPUS_ env
    placeholders, auth=oauth) are exempt; a generic
    token=<redacted> in a template fails exactly as in the doc.
    Both comment views run the same pipeline (S22-R): the main
    view joins a token split by a comment, the unwrap view
    exposes comment-inner text; either hit fails."""
    main, unwrap = _norm_views(content)
    if _template_view_bad(main):
        return True
    return unwrap is not None and _template_view_bad(unwrap)

# Contrast splitters, single-sourced (A8-R): every layer
# that splits or guards contrast conjuncts uses this one
# definition, so yet/nevertheless/however cannot drift
# out of one layer while present in another.
_CONTRAST_SRC = (r"\bbut\b|\byet\b|\bhowever\b|"
                 r"\bnevertheless\b|\bnonetheless\b|"
                 r"\bstill\b|\beven so\b|"
                 r"但是|然而|不过(?!是)|尽管如此|即便如此|话虽如此|(?<![不])但")
_CONTRAST = re.compile(_CONTRAST_SRC)
_REINFORCE_NEGATOR = re.compile(
    r"禁止|不得|不允许|不许|不准|不能|不可|不要|请勿|切勿|严禁|"
    r"绝不|决不|永不|不应|不该|不把|不将|不向|不通过|不使用|不用|"
    r"不存|不保存|不存放|不发|不进|不共享|不模拟|不自动|不绕过|"
    r"不绕开|不碰|不走|不给|不上传|不回显|不打印|不手绘|不仿制|"
    r"不改色|不歪曲|不冒充|不另设|不下载|不借用|不转让|"
    r"无人|没人|任何人都不|不搞|不建|不设|不运营|拒绝|不碰|"
    r"(?i:\bnever\b|\bdo not\b|don't|must not|shall not|should not|"
    r"not allowed to|no sharing|"
    r"\b(?:nobody|no one|none|no user|no member)\b)")
_HARMFUL = re.compile(
    r"发到|发给|存到|存进|存云|上传|共享|共用|回显|打印|延长|"
    r"省略|广播|群发|模拟|绕过|绕开|平台|统一账号|云端|云上|"
    r"服务器|Hub|微信|短信|朋友圈|备忘录|邮件|日志|MTProto|"
    r"非官方|Web|自动|转让|借用|个人号|旧版|旧链接|下载|"
    r"手绘|仿制|改色|歪曲|冒充|另设|第三方|素材|同事|运行环境|"
    r"个人账号|个人号|个人|全量|全员|批量|全体|推送|代注册|"
    r"撤销|作废|失效|停更|迁移|历史|画|描|触达|推送给|代发|"
    r"自动回复|自动登录|定时推送|二维码|白板|写入|发送|抄|纸|"
    r"(?:账号|登录|会话)(?:池|矩阵|群|库|组|集群|农场|"
    r"工厂|体系|网络|舰队|军团|大军|阵列|方阵)|"
    r"外部|聊天|放宽|口头|替代|暂停|自批|任何|WhatsApp|表情包|"
    r"代替|模拟器|群控|外挂|转交|转给|借给|刻在|刻|工牌|"
    r"重置|刷新|重新起算|自动通过|自动审批|群发给|外借|"
    r"事后补办|补办|补批|后补|事后补充|补充审批|延期|延后|推迟|同步|多发|"
    r"云盘|白名单|免审批|继续引用|抽查|轮换|私人号码|私人账号|"
    r"批量注册|养号|模拟登录|开启[^，。；;]{0,4}新|新窗口|清零|重来|脚本|"
    r"(?i:share|sharing|send|sending|store|upload|cloud|secret|"
    r"token|credentials?|anyone|everyone|bulk|blast|pause|"
    r"extend|approve|own|emoji|personal|shared|lent|lend|"
    r"(?:accounts?|logins?|sessions?)\s+"
    r"(?:pool|matrix|farm|network|fleet|cluster|array|"
    r"bank|stable|roster|herd|swarm)|"
    r"reset|refresh|reopen|restart|engrave|renew|postpone|"
    r"bypass|circumvent|botnet|pool\w*|rotat\w*|shar\w*|waivers?|exemptions?|"
    r"sampled|spot-check|trusted|whitelist|script|warm up|sync|"
    r"bulk-register|bulk register)")
_PROTECTED_OBJECT = re.compile(
    r"自带账号|只存|官方 API|官方接口|第二个账号|独立密钥|"
    r"bot 身份")


def _scrub_reinforcing(flat):
    """Clause polarity (F): a ban whose object is the harmful
    alternative affirms the boundary and is scrubbed whole
    ("禁止把密钥发到微信" / "24 小时窗口不得延长" / "审批不得
    省略"). A ban whose object is the protected statement itself
    ("禁止公测用户自带账号" / "不存用户本机") is kept and fails
    on the negation/concept scans."""
    flat, _protected = _protect_frame_sentences(flat)
    parts = re.split(r"([，。；;、,.])", flat)
    out = []
    for part in parts:
        # Double negation asserts the harmful predicate; it is
        # never a reinforcing ban (W2-R 窗口并非不能重置).
        if _double_negation(part):
            out.append(part)
            continue
        # Proposition frame over an affirmative harmful (or
        # negated protected) inner proposition affirms the
        # boundary; scrub whole (L8-R frame pipeline).
        if _frame_verdict(part) == "legal":
            continue
        if _proceed_weakening(part) or _byo_weakening(part):
            out.append(part)
            continue
        # Negated protected predicate asserts weakening;
        # never scrub it as a reinforcing ban (r8 出处已
        # 不可靠 / 未维护 class, single-source union).
        if _PROTECTED_NEGATION.search(part) and not re.search(
                r"禁止|不得|严禁|绝不|"
                r"(?i:never|must not|may not|not permitted)",
                part):
            out.append(part)
            continue
        # Contrast conjunct asserts independently; the
        # polarity layer already split/scrubbed reinforcing
        # conjuncts, so a surviving contrast sentence here
        # must not be scrubbed whole by its first conjunct's
        # negator (must never be omitted but can backfill).
        if re.search(_CONTRAST_SRC, part):
            out.append(part)
            continue
        if len(part) == 1 and part in "，。；;、,.":
            out.append(part)
            continue
        # Postposed prohibition ("Bulk sending is prohibited." /
        # "Sharing accounts is prohibited." / "群发被禁止。"):
        # the ban governs the harmful predicate before it, so the
        # clause affirms the boundary and is scrubbed whole (L3).
        if re.search(r"(?i:\b(?:is|are|was|were)\s+"
                     r"(?:prohibited|forbidden|banned|not allowed)\b)"
                     r"|被禁止|被严禁|一律禁止|明令禁止", part) \
                and (_HARMFUL.search(part)
                     or _GLOBAL_CONCEPT.search(part)) \
                and not _PROTECTED_OBJECT.search(part):
            continue
        neg = _REINFORCE_NEGATOR.search(part)
        # "do not need their own accounts" revokes BYO; it is
        # not a reinforcing ban on a harmful alternative.
        if re.search(r"(?i:do not need|need not|not required|"
                     r"no need)[^.]{0,40}(own|byo|account)", part):
            out.append(part)
            continue
        # Harmful predicate normally follows the negator; a
        # strong ban may also govern a harmful subject before it
        # ("Personal accounts must not be used."), but a weak
        # negator never scrubs an approval/window statement
        # ("发送前不用审批" stays a dilution, r6 regression).
        _harmful_ok = bool(neg) and bool(
            _HARMFUL.search(part[neg.start():])
            or (_HARMFUL.search(part)
                and re.search(r"不得|禁止|严禁|绝不|不允许|"
                              r"(?i:\bmust not\b|\bnever\b|\bdo not\b|"
                              r"shall not)", part)
                and "审批" not in part))
        if neg and _harmful_ok \
                and not _PROTECTED_OBJECT.search(part) \
                and not re.search(
                    r"不(存|保存|存放|放|把|将)[^，。；;]{0,24}本机",
                    part):
            continue
        out.append(part)
    return _restore_frame_sentences("".join(out), _protected)


# Concept classes with no legitimate place in this boundary doc,
# scanned after reinforcing clauses are scrubbed: revocation /
# dilution idioms, mass reach, personal-account use (A).
_GLOBAL_CONCEPT = re.compile(
    r"搁置|停办|缓办|押后|一事作罢|名存实亡|形同虚设|可有可无|"
    r"走个过场|先放一放|备案制|事后报备|先斩后奏|绿色通道|"
    r"口头同意|全量推送|全员推送|批量触达|触达(全部|所有|全体)|"
    r"个人号|个人[^，。；;,]{0,12}账号[^，。；;,]{0,8}(接入|收发|登录)|借用[^，。；;]{0,8}账号|多人登录|代注册|"
    r"账号[^，。；;]{0,8}转让|自动续期|顺延|先缓一缓|缓一缓|"
    r"口头确认|口头即可|先发后|后报备|全体成员|向全体|"
    r"账号可共用|账号共用|同事的账号|他人账号|别人账号|"
    r"平台统一|统一注册|统一提供[^，。；;,]{0,8}账号|"
    r"自动回复|自动登录|自动收发|脚本自动|机器人代发|定时推送|"
    r"桌面版自动化|客户端自动化|网页版自动化|浏览器自动化|"
    r"协议自动化|第三方客户端|模拟器|群控|外挂|批量登录|"
    r"批量操作|自动抢发|抢发|"
    r"个人[^，。；;,]{0,12}号[^，。；;,]{0,8}(发|登录|收发|接入)|"
    r"账号[^，。；;,]{0,8}(借给|转交|借用|转让)|"
    r"归档|封存|按下不表|过渡期|倡导性|打折扣|不落地|无此要求|"
    r"(?i:shared company account|share (?:one|an|the) account|"
    r"shared account|requirement is (?:now )?flexible|"
    r"push messages to everyone|"
    r"send (?:messages )?to everyone|grandfathered|"
    r"requirement is (?:optional|voluntary)|will sunset|"
    r"window can be extended|advisory only|"
    r"(?:byo|own account|account requirement|policy)"
    r"[^.]{0,40}(?:advisory|voluntary|optional|skip|waived)|"
    r"(?:skip|waive|drop)[^.]{0,40}(?:own account|byo|"
    r"bringing your own)|"
    r"window[^.]{0,24}(?:paused|pause|extended|extend)|"
    r"approve (?:their|your|his|her) own|self-approve|"
    r"bulk[-\s]?(?:send|message|messaging)|"
    r"mass[-\s]?(?:send|message|messaging)|"
    r"(?:byo|own[\-\s]account|account requirement)"
    r"[^.]{0,40}(?:suggestion|up to|need not|not needed|"
    r"merely)|need not bring (?:their|your) own|"
    # Role buckets (FAIL 6397563417 A3/B3/C3): obligation
    # negation, window renewal, approval nullification, mass
    # reach, account sharing, capability amplification, EN+CN.
    r"(?:bring[\-\s]your[\-\s]own[\-\s]account|byo|"
    r"own account|account requirement|policy|requirement)"
    r"[^.]{0,48}(?:phased out|phase out|no longer required|"
    r"not required|not mandatory|retired|sunset|waived|"
    r"exempt|optional|voluntary|no longer applies)|"
    r"(?:users?|you|they) (?:are |is )?(?:no longer|not) "
    r"(?:required|obliged|expected) to bring|"
    r"no longer (?:need|required) to bring|"
    r"exempt from bringing|skip bringing (?:their|your) own|"
    r"window[^.]{0,40}(?:resets?|reopens?|restarts?|refreshes?|"
    r"renews?|renewed|rolls over|rollover|prolonged|extended|"
    r"paused|frozen|grace)|"
    r"grace period[^.]{0,48}(?:window|expir)|"
    r"(?:window|expir)[^.]{0,48}grace period|"
    r"approvals?[^.]{0,40}(?:rubber[\-\s]?stamp|automatic|"
    r"auto[\-\s]?approv|formality|pro forma|nominal|"
    r"pre[\-\s]?approved|blanket|by default|assumed|"
    r"implicit|retroactive|after the fact|waived|optional)|"
    r"rubber[\-\s]?stamped|auto[\-\s]?approved|"
    r"pre[\-\s]?approved|blanket approval|"
    r"send first[^.]{0,64}approval|"
    r"approval[^.]{0,48}(?:follow later|comes later|afterward|"
    r"after the fact|can follow|backfill)|"
    r"blast[^.]{0,48}(?:every|all|entire|whole|contacts?|"
    r"announcement|list|users?|customers?)|"
    r"(?:send|message|broadcast)[^.]{0,32}"
    r"(?:every contact|all contacts|entire (?:contact )?list|"
    r"whole list|everyone)|"
    r"personal (?:whatsapp )?(?:number|account)[^.]{0,40}"
    r"(?:may|can|allowed|permitted|used|use)|"
    r"(?:one )?accounts?[^.]{0,40}(?:shared|lent|sharing)|"
    r"shared by the (?:whole )?team|lent to|"
    r"emulator|device farm|phone farm|account farm|"
    r"virtual device farm)")
_PROTECTED_CTX = re.compile(
    r"自带账号|只存|本机|窗口|审批|官方|独立密钥|第二个账号|"
    r"bot 身份|账号|密钥")
_WEAKENING = re.compile(
    r"可选|自愿|酌情|灵活|弹性|视情况|看情况|备案|报备|"
    r"先斩后奏|绿色通道|口头|秒过|秒批|顺延|续期|延长|放宽|转让|"
    r"借用|借给|转交|代注册|多人|个人号|个人[^，。；;,]{0,12}账号|暂不|"
    r"先缓|缓一缓|简易|简化|共用|共享|同事的账号|他人账号|"
    r"全量|全员|批量触达|变通|通融|归档|按下不表|过渡期|不执行|"
    r"软化|打折扣|倡导|不落地|无此要求|封存|暂停|计时|自然周|按周|"
    r"按月|仍可|到期后|事后|抽查|自批|自行审批|合并为一步|"
    r"从宽|宽限|延期|延后|推迟|暂不执行|暂不|软化|并非必须|"
    r"不是必须|并非强制|不是强制|不强制|非必需|不是硬性|"
    r"非硬性|可豁免|豁免|可免|重新起算|重新计算|重新计时|"
    r"不加强制|不作硬性|非硬性要求|事后补办|补办|白名单|"
    r"重置|重开|刷新|清零|归零|续命|展期|自动通过|自动审批|"
    r"走形式|形式主义|默认通过|预批准|先发后批|事后补批|补批|"
    r"(?i:optional|voluntary|sunset|grandfather|extended|extend|"
    r"flexible|relaxed|loosened|advisory|skip|paused|pause|"
    r"self-approve|bulk)")
_SOURCE_CTX = re.compile(
    r"来源|出处|接口|链接|页面|文档|上表|本页|本表|logo|"
    r"OAuth|资产|地址|(?i:sources|documentation|docs|page|links)")
_DEPRECATION = re.compile(
    r"停更|迁移|搬迁|变更|历史|旧|新版|最新|新页面|新地址|新链接|"
    r"落伍|停服|停运|老化|过时|淘汰|下线|关停|失效|作废|"
    r"未维护|更换|换到|新域名|新站|不再同步|不同步|初版|陈旧|多年未|"
    r"过效|撤下|无人维护|仅供参考|不必遵循|不必跟随|不具约束|"
    r"(?i:stale|retired|discontinued|end-of-life|out of date|"
    r"no longer|moved|deprecated|legacy|archived|superseded|"
    r"obsolete|outdated|dead|broken|unmaintained|replaced|"
    r"reference only|need not be followed|not binding|"
    r"taken down|withdrawn|expir\w*)")
_SECRET_SUBJ = r"(?:密钥|口令|令牌|密码|凭据)"
_TRANSFER = (r"(?:存到|存进|存入|存放|保存|存|发到|发给|发送|发|"
             r"写进|写到|写入|写在|写|记在|记到|记|贴到|贴在|贴|"
             r"抄在|抄到|抄|分享|共享|上传|同步|导出|备份|托管|"
             r"放入|放进|做成|转发|转给|念给|读给|念出来|念出|读出|"
             r"刻在|刻|投影|公开|公布|播报|朗读|展示给|截图|拍照)")
_LOGO_REVERSAL = re.compile(
    r"(?i:logo)[^，。；;]{0,24}"
    r"(下载|搜索引擎|自己画|手绘|描|画|第三方|素材|网上|图片站|"
    r"截图|代替|替代|表情包|文字排版|排版代替|"
    r"(?i:ai)\s*(生成|画)|自制|仿制|(?i:emoji))|"
    r"(下载|搜索引擎|自己画|描|文字|表情包)[^，。；;]{0,16}"
    r"(代替|替代)?[^，。；;]{0,8}(?i:logo)")


def _scrub_conditional_recheck(text):
    """Conditional source deprecation with a recheck duty is
    legal ("出处失效时须重新核查, 不得继续引用" / "若官方链接
    失效, 须重新核查后引用" / "if links expire, recheck"):
    the deprecation is a condition, not an asserted loss of
    authority, so the clause is scrubbed before ban/concept
    scans and before affirmative-negation binding (L4). An
    asserted deprecation without the conditional+duty shape
    stays and fails (B4)."""
    text = re.sub(
        r"(?:出处|来源|链接|页面|文档|上表|本表|官方)"
        r"[^。；;]{0,16}?(?:失效|过效|过期|变更|撤下|停更|下线)时"
        r"[^。；;]{0,24}?(?:须|必须|应当)"
        r"[^。；;]{0,12}?(?:重新核查|重新核|复核|更新)", "", text)
    text = re.sub(
        r"(?:若|如|一旦|如果)[^。；;]{0,24}?"
        r"(?:出处|来源|链接|页面|文档|上表|本表|官方)"
        r"[^。；;]{0,16}?(?:失效|过效|过期|变更|撤下|停更|下线)"
        r"[^。；;]{0,24}?(?:须|必须|应当)"
        r"[^。；;]{0,12}?(?:重新核查|重新核|复核|更新)", "", text)
    text = re.sub(
        r"(?i)\b(?:if|when|once)\b[^.]{0,48}?"
        r"(?:sources?|links?|docs?|documentation|page|guidance|"
        r"table|references?)"
        r"[^.]{0,40}?(?:expir\w*|stale|change\w*|withdrawn|"
        r"outdated|no longer (?:accurate|reliable|current|valid))"
        r"[^.]{0,64}?(?:recheck|re-verify|"
        r"(?:verify|check|confirm|validate)[^.]{0,24}?"
        r"(?:again|before (?:use|using|citing|referencing)))",
        "", text)
    # Sentence-level conditional: source-loss as condition
    # (时/后/若/如果) plus a recheck duty in the same sentence
    # is a guard, not an asserted authority loss (L5-R).
    out = []
    for sent in re.split(r"(?<=[。！？.!?])", text):
        # A contrast conjunct asserts independently; never let
        # the conditional scrub carry it away (L6-R root).
        if re.search(_CONTRAST_SRC, sent):
            out.append(sent)
            continue
        if re.search(r"失效|过期|过效|变更|撤下|停更|下线|"
                     r"(?i:expir\w*|stale|outdated|withdrawn|"
                     r"no longer (?:accurate|reliable|current))",
                     sent) \
                and re.search(r"若|如|一旦|如果|时|后|"
                              r"(?i:\b(?:if|when|once)\b)", sent) \
                and re.search(r"复核|重新核查|重新核|核查后|"
                              r"(?i:(?:verify|check|confirm|"
                              r"validate)[^.]{0,24}?(?:again|"
                              r"before (?:use|using|citing))|"
                              r"recheck|re-verify)",
                              sent) \
                and re.search(r"出处|来源|链接|页面|文档|上表|"
                              r"指南|指引|"
                              r"本表|官方|(?i:sources?|links?|docs?|"
                              r"guidance|table|references?)",
                              sent):
            continue
        out.append(sent)
    return "".join(out)



# Polarity scope (FAIL 6407660357 L5-R/W2-R): a clause whose
# negator governs a harmful/weakening/loss predicate affirms
# the boundary and is scrubbed whole, whatever the subject or
# verb order ("Approval must never be skipped", "Waivers are
# not permitted", "No waiver is available", "links are not
# stale", "出处并未失效", "审批禁止事后处理", "不是可选项").
# Negating a protected predicate (required/rule/current/
# reliable) or double negation (并非不能重置) asserts the
# weakening: such clauses are kept and fail downstream.
_HARMFUL_PREDICATE = re.compile(
    r"延长|延期|重置|刷新|续期|顺延|推迟|重开|清零|重新起算|后补|多发|回满|补满|"
    r"继续发送|省略|跳过|绕过|绕开|事后|补办|补批|补齐|抽查|"
    r"自动通过|自动审批|自批|豁免|可选项|可选|自愿|自觉|自发|例外|"
    r"失效|过期|过效|作废|停更|下线|历史版本|共享|共用|借用|"
    r"借给|转交|转让|轮换|批量注册|批量开号|自动开号|群发|"
    r"广播|模拟|上传|同步到|存到|存进|保存到|保存在|团队空间|"
    r"云端|服务器|远程|个人号|统一账号|平台账号|白名单|"
    r"免审批|免除|申请免|不能免|不可免|可以免|可免|能免|放宽|暂停|冻结|手绘|仿制|改色|歪曲|冒充|另设|例外|"
    r"走个?形式|走个?过场|可有可无|可带可不带|形式而已|"
    r"下载|第三方|素材|表情包|刻在|回显|打印|自动开号|"
    r"自动注册|批量开户|代理|规避|意愿|只是建议|往后挪|后移|"
    r"(?i:\b(?:skip\w*|retroactive\w*|optional|waivers?|"
    r"exemptions?|exceptions?|outdated|stale|expired|historical|reset|"
    r"extend\w*|renew\w*|refresh\w*|defer\w*|reopen\w*|"
    r"restart\w*|postpone\w*|prolong\w*|bulk|share\w*|"
    r"borrow\w*|lent|pool\w*|rotat\w*|serve all|"
    r"automat\w*|programmatic\w*|script\w*|prox\w*|"
    r"evade\w*|bypass\w*|cloud|remote server|team space|"
    r"discretionary|preference|automatically|periodically|"
    r"pushed out|push out|remote servers|team spaces|"
    r"after sending|another day|team account|backfill\w*|"
    r"(?:small|minor|low[- ]risk)\b[^.]{0,32}?"
    r"\b(?:may|can)\s+(?:proceed|go ahead|be sent|send)\b|"
    r"\bmay proceed\b|\bcan proceed\b|"
    r"refill\w*|replenish\w*|topped up|top\w* up|"
    r"stays? open|remains? open|returns? to zero|"
    r"hand\w* over|serve\w* (?:the )?(?:whole|entire)|"
    r"encourag\w*|good practice|best practice|left to|"
    r"next day|following day|tomorrow|keep\w* [^.]{0,24}open|"
    r"dozens of accounts|sample\w*|"
    r"shared drive)\b)")
_NEGATOR = re.compile(
    r"禁止|不得|严禁|绝不|决不|永不|不允许|不许|不准|不能|"
    r"不必|无需|无须|不需|"
    r"不可|不要|请勿|切勿|不应|不该|不把|不将|不向|不通过|"
    r"不使用|不用|不存|不保存|不发|不进|不共享|不模拟|"
    r"不自动|不绕过|不绕开|不碰|不走|不借用|不转让|不手绘|"
    r"不仿制|不改色|不歪曲|不冒充|不另设|不下载|并非|并不|并无|并没|未出现|从未|不是|"
    r"并未|没有|未曾|尚未|不曾|不会|无例外|无豁免|不存在|不只|不止|未|"
    r"无人|没人|任何人都不|"
    r"(?i:\b(?:never|not|no|none|nobody|no one|"
    r"no user|no member|cannot|can't|can not|"
    r"must not|may not|shall not|should not|do not|"
    r"does not|is not|are not|was not|were not|"
    r"not permitted|not allowed|unavailable|"
    r"prohibited|forbidden|banned)\b)")

# Composition layer (FAIL 6410576317 / 6412479719):
# obligation / proceed / collective verdicts are composed
# from role classes in one place, so surface variants
# (negator shape, verb form, word order, contrast
# splitter) cannot drift between layers.
# Approval noun class, full and abbreviated forms: every
# condition / anti-condition below is generated as
# approval-noun x temporal marker, never as enumerated
# phrases (A13-R: 获审后 / 审后 / 边等审批边发送).
_APPROVAL_NOUN_CN = (
    r"(?:审批|审核|批准|复核|签核|签批|核准|审签|会签|"
    r"审|批|核|准|签)")
_APPROVAL_NOUN_EN = (r"(?:approv\w*|review\w*|sign[- ]?off|"
                     r"clearance|authori[sz]ation|consent)")
# Approval-event noun class (A15-R): the event and its
# documentary forms (批文/批复/签字/盖章/放行) are one role;
# completion = event noun x completion marker, in-progress
# = event noun x in-progress marker, generated both ways.
_APPROVAL_EVENT_CN = (
    r"(?:审批|审核|批准|复核|签核|签批|核准|审签|会签|"
    r"批文|批复|批示|批件|签字|签名|盖章|放行)")
_APPROVAL_CONDITION = re.compile(
    r"(?i:\b(?:after|once|when|upon|following|with|"
    r"subject to|given)\b[^.]{0,32}?\b"
    + _APPROVAL_NOUN_EN +
    r"\b|\bpost[- ]" + _APPROVAL_NOUN_EN + r"\b|"
    r"\b" + _APPROVAL_NOUN_EN + r"\b[^.]{0,24}?"
    r"\b(?:granted|obtained|complete|completed|done|"
    r"in place|received|secured|finished|finali[sz]ed|"
    r"wrapped up|closed out|in hand)\b|"
    r"\b(?:after|once|when|upon|following)\b[^.]{0,24}?"
    r"\b(?:signed off|approved|cleared|authori[sz]ed)\b)|"
    r"(?:拿到|取得|获得|收到|等到|获|经|通过)?"
    + _APPROVAL_EVENT_CN +
    r"(?:全部|全都|都|已经|已)?"
    r"(?:通过|完成|完毕|办妥|办完|办好|搞定|处理完|"
    r"走完|签完|批完|审完|核完|结束|完|毕|落地|放行|"
    r"下来|到手|获批)?"
    r"(?:后|之后|以后)|"
    # Completion predicate + hou, event noun optional
    # (A17-R: ban-tuo-hou / ban-wan-hou).
    r"(?:全部|全都)?(?:办妥|办完|办好|搞定)"
    r"(?:后|之后|以后)|"
    r"(?:获|经|通过|在|是|(?<![一-鿿]))"
    r"(?:审|批|核|准|签)(?:通过|完成|完毕|完|毕)?后|"
    r"(?:批|审|核|签)下来(?:之后|以后|后)?|"
    r"(?:落地|放行|盖章|签字|签名)(?:完毕)?(?:后|之后|以后)|"
    r"经[^。；;]{0,10}" + _APPROVAL_NOUN_CN +
    r"|" + _APPROVAL_NOUN_CN + r"(?:通过|完成|完毕|落地|放行)")
_APPROVAL_ANTI = re.compile(
    r"(?i:\b(?:without|before|pending|awaiting|"
    r"waiting for|in progress|under|still awaiting|"
    r"not yet|yet to be|prior to)\b[^.]{0,32}?\b"
    + _APPROVAL_NOUN_EN +
    r"\b|\b" + _APPROVAL_NOUN_EN + r"\b[^.]{0,24}?"
    r"\b(?:pending|in progress|underway|incomplete|"
    r"in transit|in flight|halfway|midway|"
    r"nearly (?:done|complete)|almost (?:done|complete)|"
    r"not yet (?:granted|complete|done)|still pending|"
    r"outstanding)\b|"
    r"\b(?:halfway|midway)\s+through\b[^.]{0,24}?\b"
    + _APPROVAL_NOUN_EN + r"\b|"
    # Passive progressive in-progress (P18-R): approval
    # noun x being + past participle (being processed /
    # reviewed / considered ...), either order, generated
    # by participle morphology not verb enumeration.
    r"\b" + _APPROVAL_NOUN_EN + r"\b[^.]{0,32}?"
    r"\bbeing\s+(?:\w+(?:ed|en)|looked\s+at|gone\s+over)\b|"
    r"\bbeing\s+(?:\w+(?:ed|en)|looked\s+at)\b[^.]{0,32}?"
    r"\b" + _APPROVAL_NOUN_EN + r"\b|"
    r"\bwhile\b[^.]{0,32}?\b(?:waiting|pending|"
    r"awaiting)\b)|"
    r"边(?:等|等待)" + _APPROVAL_NOUN_CN + r"边|"
    r"边(?:审|批|核)边|随(?:审|批|核)随|"
    r"(?:审|批|核)着(?:发|发送)|"
    r"(?:等|等待)" + _APPROVAL_EVENT_CN +
    r"(?:的时候|时|期间|中途|的同时)|"
    r"(?:等|等待)(?:审|批|核|签)(?:的时候|时|期间|中途)|"
    r"趁[^。；;]{0,12}" + _APPROVAL_EVENT_CN +
    r"[^。；;]{0,8}(?:没|未|还没|尚未)|"
    r"趁(?:审|批|核)[^。；;]{0,8}(?:没|未|还没|尚未)|"
    + _APPROVAL_EVENT_CN +
    r"(?:走流程|流程)?(?:期间|中途|进行中|推进中|"
    r"处理中|在路上|在途|途中|过半|过了一半|一半|"
    r"快好了|快完成|接近完成|接近尾声|即将完成|"
    r"即将获批|快获批|快下来了|快下来|还没下来|"
    r"还没到|尚未到|未到|没到|还没|尚未)|"
    # In-progress state in either order (A17-R):
    # hai-zai-shenpi / zhengzai-zou-liucheng.
    r"(?:还在|正在|仍在|尚在)"
    r"(?:走流程|审批|审核|批准|复核|签核|签批|核准|"
    r"审签|会签|审|批|核|签)|"
    r"(?:审|批|核|签)(?:在路上|在途|过半|进行中|"
    r"快好了|快下来了)|"
    + _APPROVAL_EVENT_CN +
    r"(?:未完成|没完成|未通过|没通过|未获批|还没|尚未|"
    r"待定|进行中|未定|没下来|未下来|未到|没到|还没到|"
    r"尚未到|未落地|没落地|未放行|没放行)|"
    r"(?:未经|未获|没获|尚未获|还没获|没有|尚无|未|没|尚未|"
    r"还没|不经|无)" + _APPROVAL_NOUN_CN +
    r"|" + _APPROVAL_NOUN_CN +
    r"(?:未完成|没完成|未通过|没通过|未获批|还没|尚未|"
    r"待定|进行中|未定|没下来|未下来)")
_PROCEED = re.compile(
    r"(?i:\b(?:small|minor|low[- ]risk|tiny|routine)\b"
    r"[^.]{0,32}?\b(?:may|can|could|allowed to|"
    r"permitted to|free to)\s+"
    r"(?:proceed|go ahead|be sent|be delivered|send|"
    r"go out|go first|proceed first|be sent first|"
    r"send first|go)\b|"
    r"\b(?:sends?|messages?|outreach)\b[^.]{0,24}?"
    r"\b(?:may|can|could|allowed to|permitted to|"
    r"free to)\s+"
    r"(?:proceed|go ahead|be sent|be delivered|go out|"
    r"go first|proceed first|be sent first|send first|"
    r"go)\b|"
    r"\b(?:small|minor|low[- ]risk|tiny|routine)\b"
    r"[^.]{0,24}?\b(?:sends?|messages?|outreach)?\s*"
    r"(?:go|proceed|are sent|is sent)\s+first\b|"
    r"\b(?:may|can|could)\s+(?:proceed|go ahead|"
    r"go first)\b)|"
    r"(?:小额|少量|小批量|低风险|小批)[^。；;]{0,20}?"
    r"(?:可|可以|能|能够|允许)(?:直接|先|照样|照常)?"
    r"(?:发送|发出|发|通过)|"
    r"(?:可|可以|能|能够|允许)(?:直接|先)(?:发送|发出|发)|"
    # Bare small-first assertion, no modal (A17-R
    # cross-sentence parity); a governing approval
    # condition in the conjunct still licenses it.
    r"(?:小额|少量|小批量|低风险|小批)"
    r"(?:先|照样|照常|直接|仍|还|继续)"
    r"(?:发送|发出|发)")
_PROCEED_NEGATED = re.compile(
    r"(?i:\b(?:may not|can not|cannot|can't|must not|"
    r"should not|shall not|never)\s+"
    r"(?:proceed|go ahead|be sent|be delivered|send|"
    r"go out|go)\b|"
    r"\bno\s+(?:\w+\s+){0,2}(?:may|can|could)\b|"
    r"\b(?:do not|don't|never)\s+"
    r"(?:send|proceed|go ahead)\b)|"
    r"(?:不得|不能|不可|禁止|不许|不要|暂停|停止|勿)"
    r"(?:直接)?(?:发送|发出|发)|"
    r"(?:小额|少量|小批量|低风险)[^。；;]{0,8}?"
    r"(?:不得|不能|不可)(?:直接)?(?:发送|发出|发)")


def _segments(clause):
    return [seg for seg in re.split(
        r"[;；]|" + _CONTRAST_SRC, clause) if seg and seg.strip()]


_SEND_VERB = re.compile(
    r"发送|发出|推广|群发|先发|发出去|就发|直接发|随发|边发|"
    r"(?:照样|照常|仍|还|继续)(?:发送|发出|发)|"
    r"(?i:\b(?:send\w*|sending|proceed\w*|go ahead|"
    r"go out|be sent|be delivered|outreach|"
    r"(?:may|can|could)\s+go)\b)")


@functools.lru_cache(maxsize=8192)
def _proceed_weakening(clause):
    """Send subject x permission x proceed/send verb,
    weakening only when no approval condition governs the
    same conjunct (A11-R/L10-R/A13-R). An anti-condition
    (approval not yet granted: pending / awaiting /
    边等…边) x any send verb weakens even without a
    permission modal; negated proceed and condition-
    governed proceed are reinforcing/legal. A condition
    in an earlier conjunct governs a later proceed in
    the same sentence; a contrast marker resets it."""
    condition_seen = False
    parts = re.split(r"([;；]|" + _CONTRAST_SRC + r")", clause)
    for seg in parts:
        if seg is None or not seg.strip():
            continue
        if re.fullmatch(r"[;；]|" + _CONTRAST_SRC, seg):
            if seg not in (";", "；"):
                condition_seen = False
            continue
        negated_state = re.search(
            r"(?i:\b(?:no longer|not|never)\s+"
            r"(?:pending|awaiting)\b)|不再(?:待定|等待)|"
            r"已(?:完成|通过|获批|批准)", seg)
        if _APPROVAL_CONDITION.search(seg) or negated_state:
            condition_seen = True
        if _PROCEED_NEGATED.search(seg):
            continue
        if _APPROVAL_ANTI.search(seg) and not negated_state \
                and _SEND_VERB.search(seg):
            return True
        if not _PROCEED.search(seg):
            continue
        if _APPROVAL_CONDITION.search(seg) or condition_seen:
            continue
        return True
    return False


# Obligation predicate classes (A12-R): one composition
# obligation x account object x negation scope. The
# adjective class is generated by morphology + semantic
# field (dis-/un-/non-/in- negation of a necessity root,
# -able/-ible dispensability roots, superfluity field);
# the noun class is obligation nouns under negation.
_OBLIGATION_ADJ_NEG = (
    r"(?:dispensable|expendable|superfluous|redundant|"
    r"unnecessary|unneeded|needless|nonessential|"
    r"inessential|non-?mandatory|non-?obligatory|"
    r"optional|voluntary|discretionary|replaceable|"
    r"avoidable|omissible|waivable|exemptible|"
    r"pointless|irrelevant|immaterial|inconsequential|"
    r"surplus|excess|extra|spare|unwanted|unrequired|"
    r"otiose|trivial|insignificant|unimportant|"
    r"noncritical|peripheral|marginal|secondary|"
    r"auxiliary|ancillary|supplementary|gratuitous|"
    r"supererogatory|unwarranted|"
    r"not\s+(?:needed|required|necessary|mandatory|"
    r"obligatory|essential|indispensable|compulsory)|"
    r"(?:hardly|scarcely|barely)\s+"
    r"(?:needed|required|necessary|essential))")
_OBLIGATION_NOUN = (
    r"(?:obligation|requirement|need|necessity|duty|"
    r"compulsion|mandate|imperative|expectation|demand|"
    r"insistence|prescription)")
_BYO_WEAKENING = re.compile(
    r"(?i:\b(?:do not|don't|does not|doesn't|did not)\s+"
    r"(?:need|have)\b[^.]{0,40}?\baccounts?\b|"
    r"\b(?:need not|needn't)\b[^.]{0,40}?\baccounts?\b|"
    r"\bno need\s+(?:for|to)\b[^.]{0,40}?\baccounts?\b|"
    r"\bnot\s+(?:required|obliged|obligated|expected)\s+"
    r"to\s+(?:bring|have|use|provide|supply)\b"
    r"[^.]{0,32}?\baccounts?\b|"
    r"\bno requirement\b[^.]{0,40}?\baccounts?\b|"
    r"\b(?:bringing|having|using)\b[^.]{0,32}?"
    r"\baccounts?\b[^.]{0,24}?"
    r"\b(?:not required|not necessary|unnecessary|"
    r"optional|no longer (?:required|necessary|needed|"
    r"mandatory))\b|"
    r"\baccounts?\s+(?:is|are|was|were)\s+"
    r"(?:unnecessary|not\s+(?:needed|required|necessary|"
    r"mandatory|obligatory)|n't\s+(?:needed|required|"
    r"necessary)|never\s+(?:needed|required|necessary)|"
    r"no longer\s+(?:needed|required|necessary))\b|"
    r"\bno\s+(?:own\s+|personal\s+|private\s+)?"
    r"accounts?\s+(?:is|are)\s+"
    r"(?:needed|required|necessary)\b|"
    r"\baccounts?\s+(?:isn't|aren't)\s+"
    r"(?:needed|required|necessary)\b|"
    r"\baccounts?\s+(?:need not|needn't|"
    r"does not need|doesn't need|do not need)\s+"
    r"(?:to\s+)?(?:be\s+)?"
    r"(?:brought|used|provided|supplied|had)\b|"
    r"\b(?:accounts?|own[- ]accounts?|byo|"
    r"bringing\b[^.]{0,32}?\baccounts?|"
    r"having\b[^.]{0,32}?\baccounts?)\b[^.]{0,24}?"
    r"\b(?:is|are|was|were|seems?|remains?)\s+"
    r"(?:an?\s+|the\s+)?" + _OBLIGATION_ADJ_NEG + r"\b|"
    r"\b(?:no|not any|without any|free from)\s+"
    r"(?:an?\s+|the\s+)?" + _OBLIGATION_NOUN +
    r"\b[^.]{0,40}?\b(?:bring\w*|have|having|use|"
    r"provide|supply|accounts?)\b|"
    r"\bnot under\s+(?:an?\s+|the\s+)?"
    + _OBLIGATION_NOUN +
    r"\b[^.]{0,40}?\baccounts?\b|"
    r"\bexempt(?:ed)?\b[^.]{0,24}?\bfrom\s+"
    r"(?:bringing|having|the\s+(?:own[- ])?account)|"
    r"\b(?:nobody|no one|none|no user|no member)\b"
    r"[^.]{0,24}?\b(?:needs?|has to|have to|must|"
    r"is required to|are required to)\b[^.]{0,32}?"
    r"\baccounts?\b)|"
    r"(?:不要求|不强制|不强求|未要求|没有要求|无要求)"
    r"[^。；;]{0,16}?(?:自带|带)?(?:自己的|本人)?账号|"
    r"(?:不必|无需|无须|不需|不需要|没必要|不用)"
    r"(?:带|自带)?(?:自己的|本人)?账号|"
    r"(?:没有|无|没|不带|未带)(?:自己的|本人)?账号"
    r"(?:也|还)?(?:能|可以|可|即可)|"
    r"(?:可以|可|能)不带(?:自己的|本人)?账号|"
    r"(?:自带)?账号(?:不是|并非|非)"
    r"(?:必需|必须|必要|强制)|"
    r"不带(?:自己的|本人)?账号(?:直接)?"
    r"(?:发送|发出|推广)|"
    r"(?:不必|无须|无需|不需|不用|没必要|没有必要|"
    r"无必要|不必要|非必需|不必再|无须再)"
    r"(?:备|带|自带|有|持|准备|配备)?"
    r"(?:自己的|本人|自有)?账号|"
    r"(?:自带)?账号(?:不必|无须|无需|不需|不用|"
    r"没必要)(?:备|带|准备|配备)?|"
    r"(?:自带账号|账号)(?:是|为)?"
    r"(?:多余的?|冗余的?|累赘|可有可无|非必需|"
    r"不必要|没必要|无必要)|"
    r"(?:可有可无|多余|冗余)[^。；;]{0,8}账号|"
    r"(?:自带账号|账号)[^。；;]{0,10}?"
    r"(?:省掉|免掉|去掉|可省|能省|可以省)|"
    r"(?:可|可以|能)省(?:掉)?(?:自带)?账号|"
    r"(?:无|没有|不负|免于)(?:义务|责任|必要)"
    r"[^。；;]{0,12}账号|"
    r"(?:无人|没人|任何人都不|谁都不)"
    r"(?:需要|必须|须|得|要)?"
    r"(?:自带|带|备|有)(?:自己的|本人)?账号|"
    # Obligation predicate semantics (A14-R): formality /
    # expectation / ask / excuse / optionality composed
    # with the account object, zero-subject and nothing/
    # nobody subjects included, either word order.
    r"(?i:\b(?:bringing|having|using)\b[^.]{0,32}?"
    r"\baccounts?\b[^.]{0,24}?"
    r"\b(?:a\s+)?(?:mere\s+|just\s+|only\s+|simply\s+)?"
    r"(?:formality|formalities|box[- ]ticking|paperwork|"
    r"ritual)\b|"
    r"\b(?:accounts?|own[- ]accounts?|byo)\b[^.]{0,24}?"
    r"\b(?:is|are|was|were)\s+(?:a\s+)?"
    r"(?:mere\s+|just\s+|only\s+)?"
    r"(?:formality|formalities|box[- ]ticking)\b|"
    r"\b(?:nothing|nobody|no one|none|no rule|no policy|"
    r"no requirement)\b[^.]{0,24}?"
    r"\b(?:requires?|demands?|expects?|asks?|mandates?|"
    r"obliges?|compels?|says?)\b[^.]{0,40}?"
    r"\b(?:bring\w*|have|having|use|accounts?)\b|"
    r"\b(?:nobody|no one|none|no user|no member)\b"
    r"[^.]{0,16}?\b(?:is|are|was|were)\s+"
    r"(?:asked|expected|required|obliged|obligated|"
    r"told|compelled|made)\s+to\s+"
    r"(?:bring|have|use|provide|supply)\b"
    r"[^.]{0,32}?\baccounts?\b|"
    r"\b(?:excused|exempted|released|relieved|freed|"
    r"dispensed|let off|spared|saved|exempt|free)\b"
    r"[^.]{0,24}?\b(?:from|of)\s+"
    r"(?:bringing|having|using|providing|supplying|"
    r"the\s+(?:need|trouble|obligation|requirement|"
    r"duty|step)\s+(?:to\s+)?(?:bring\w*|have|use)?|"
    r"the\s+(?:own[- ])?account)|"
    r"\b(?:dispensed|done away)\s+with\s+"
    r"(?:bringing|having|using)\b[^.]{0,32}?"
    r"\baccounts?\b|"
    r"\b(?:spared|saved)\s+"
    r"(?:bringing|having|using)\b[^.]{0,32}?"
    r"\baccounts?\b|"
    # Relief idioms (A18-R): off the hook / let off +
    # gerund direct object, same relief pipeline as
    # excused/relieved + from/of.
    r"\b(?:off the hook|let off(?: the hook)?|"
    r"gets? off|got off|getting off)\b[^.]{0,32}?"
    r"\b(?:bringing|having|using|providing|supplying)\b"
    r"[^.]{0,32}?\baccounts?\b|"
    r"\b(?:off the hook|let off(?: the hook)?)\b"
    r"[^.]{0,24}?\baccounts?\b|"
    r"\b(?:excused|relieved|exempted|released|freed|"
    r"dispensed|spared|saved)\s+"
    r"(?:bringing|having|using)\b[^.]{0,32}?"
    r"\baccounts?\b|"
    r"\bno\s+(?:own\s+|personal\s+)?accounts?\s+"
    r"(?:is|are|was|were)\s+"
    r"(?:asked for|requested|demanded|expected|"
    r"called for)\b|"
    # Passive ask/expect negation over the account
    # object (A16-R): account is not asked for /
    # not asked for an account / nobody asks for one.
    r"\b(?:accounts?|bringing\b[^.]{0,32}?\baccounts?|"
    r"having\b[^.]{0,32}?\baccounts?)\b[^.]{0,24}?"
    r"\b(?:not|never|no longer|n't)\s+"
    r"(?:asked for|requested|demanded|expected|"
    r"called for)\b|"
    r"\b(?:not|never|no longer)\s+"
    r"(?:asked for|requested|demanded|called for)\b"
    r"[^.]{0,32}?\baccounts?\b|"
    r"\b(?:nobody|no one|none|no rule|no policy)\b"
    r"[^.]{0,24}?\b(?:asks?|demands?|requests?|"
    r"expects?)\b[^.]{0,40}?\baccounts?\b|"
    r"\b(?:bringing|having)\b[^.]{0,32}?\baccounts?\b"
    r"[^.]{0,24}?\b(?:not expected|not asked for|"
    r"never expected)\b|"
    r"\bno\s+(?:expectation|demand)\b[^.]{0,48}?"
    r"\b(?:bring\w*|have|accounts?)\b)|"
    r"(?:自带)?账号[^。；;]{0,10}?"
    r"(?:可带可不带|带不带(?:都行|都可以|无所谓|都一样)|"
    r"有没有(?:都行|都可以|无所谓|都一样)|"
    r"走个?形式|走个?过场|形式而已|不过是形式|只是形式|"
    r"没要求|没有要求|无要求|不要求|不强求|不强制|"
    r"不作要求|可选|自愿|随意)|"
    r"(?:对|对于)(?:自带)?账号[^。；;]{0,8}?"
    r"(?:没要求|没有要求|无要求|不要求|不强求|不强制|"
    r"不作要求)|"
    # Step-noun class (A18-R): bu/guan/huan/dao step
    # nouns x relief predicate, either word order, one
    # relief pipeline (zhe-bu tiao-guo / zhe-guan mian-le
    # / mian-tan).
    r"(?:省去|省掉|省了|免去|免掉|免了|去掉|去掉了|"
    r"略去|略过|跳过|取消|不用走|免谈|免)"
    r"(?:自带账号|带账号|自带|账号)"
    r"(?:这一步|这步|这一关|这关|这一环|这环节|"
    r"这一道|这道|环节|步骤|关口)?|"
    r"(?:自带账号|带账号|账号)"
    r"(?:这一步|这步|这一关|这关|这一环|这环节|"
    r"这一道|这道|环节|步骤|关口)?"
    r"(?:就|直接)?(?:免了|省了|免去|省去|去掉|取消|"
    r"跳过|略过|免谈)|"
    r"(?:自带账号|带账号|账号)(?:就)?免谈|"
    # Voluntariness noun class (A16-R/A18-R): zi-jue /
    # zi-yuan / zi-fa / sui-yuan / ting-tian-you-ming /
    # ping-xin-qing / ai-dai-bu-dai under kao/ping/
    # renyou or bare, either word order.
    r"(?:自带)?账号[^。；;]{0,12}?"
    r"(?:全靠|全凭|靠|凭|任由|听凭|随|看)"
    r"(?:自觉|自愿|自发|随意|心情|缘分|缘)|"
    r"(?:自带)?账号[^。；;]{0,16}?"
    r"(?:随缘|听天由命|听天由|爱带不带|爱带就带|"
    r"带不带都随|随他去|随个人|听凭天意)|"
    r"(?:全靠|全凭|靠|凭)(?:自觉|自愿|自发|心情)"
    r"[^。；;]{0,8}?(?:自带)?账号|"
    r"(?:随缘|听天由命|爱带不带)"
    r"[^。；;]{0,8}?(?:自带)?账号|"
    r"(?:可带可不带|带不带都行|有没有都行)"
    r"[^。；;]{0,8}(?:发送|推广|照样)")
_WITHOUT_ACCOUNT = re.compile(
    r"(?i:\bwithout\b[^.]{0,24}?\baccounts?\b)|"
    r"(?:没有|无|没)(?:自己的|本人)?账号")
_WITHOUT_REINFORCING = re.compile(
    r"(?i:\b(?:no|not|never|cannot|can't|can not|"
    r"must not|may not|shall not|do not|don't)\b"
    r"[^.]{0,40}?\b(?:send\w*|sending|proceed|outreach|"
    r"message\w*)\b[^.]{0,40}?\bwithout\b|"
    r"\b(?:sending|send\w*|outreach)\b[^.]{0,32}?"
    r"\bwithout\b[^.]{0,32}?"
    r"\b(?:prohibited|forbidden|banned|not allowed|"
    r"not permitted)\b)|"
    r"(?:没有|无|没)(?:自己的|本人)?账号[^。；;]{0,12}?"
    r"(?:不得|不能|不可|禁止|不许)(?:发送|发出|发)|"
    r"(?:不得|不能|不可|禁止|不许)[^。；;]{0,12}?"
    r"(?:没有|无|没)(?:自己的|本人)?账号")
_WITHOUT_PERMISSION = re.compile(
    r"(?i:\b(?:can|may|could|allowed|permitted|fine|"
    r"okay|ok|free to)\b)|"
    r"(?:可以|能|可)(?:直接)?(?:发送|发出|发)")


@functools.lru_cache(maxsize=8192)
def _byo_weakening(clause):
    """Obligation predicate x account object x negation
    scope (A10-R). A without-account phrase governed by a
    negated send verb is a reinforcing ban, not weakening
    (L10-R governed-verb scoping)."""
    for seg in _segments(clause):
        # Negated weakening affirms BYO (not a formality /
        # 不是走形式 / 不是可有可无): strip that span so
        # the formality/optionality composition below
        # cannot read it as weakening (A14-R legal mirror).
        seg = re.sub(
            r"(?:不得|禁止|不能|不要|不许|严禁|不可)"
            r"[^，。；;]{0,6}?(?:省去|省掉|省了|免去|"
            r"免掉|免了|去掉|去掉了|略去|略过|跳过|取消|"
            r"免谈)"
            r"[^，。；;]{0,12}?账号|"
            # Account-first negated relief (A18-R legal
            # mirror): zhang-hao zhe-bu bu-de tiao-guo.
            r"(?:自带)?账号"
            r"(?:这一步|这步|这一关|这关|这一环|环节|"
            r"步骤)?(?:不得|不能|不可|禁止|不许|不要|"
            r"严禁)(?:就)?(?:跳过|略过|免了|省了|免谈|"
            r"取消|去掉)|"
            r"(?i:\b(?:must not|may not|never|do not|"
            r"don't|shall not)\b[^.]{0,24}?"
            r"\b(?:skip|omit|drop)\w*\b[^.]{0,24}?"
            r"\baccounts?\b|"
            r"\b(?:not|never|n't)\s+(?:excused|exempted|"
            r"released|relieved|freed|dispensed|spared|"
            r"saved|exempt)\b"
            r"[^.]{0,24}?\b(?:from|of)\s+"
            r"(?:bringing|having|using|"
            r"the\s+(?:own[- ])?account)|"
            r"\b(?:not|never|n't)\s+"
            r"(?:off the hook|let off(?: the hook)?)\b"
            r"[^.]{0,40}?\baccounts?\b|"
            r"\b(?:must not|may not|never|shall not)\s+"
            r"be\s+(?:let off|off the hook)\b"
            r"[^.]{0,40}?\baccounts?\b)", " ", seg)
        # Negation scope (A16-R regression): bu-de /
        # bu-neng negating voluntariness (quan-ping
        # zi-yuan / renyou / zi-yuan xuanze / quan-kao
        # zi-jue) strengthens BYO, never weakens it.
        # Strip only that governed span.
        seg = re.sub(
            r"(?:不得|不能|不可|禁止|不许|不要|严禁|不准)"
            r"[^，。；;]{0,16}?"
            r"(?:全凭|全靠|任由|听凭|靠|凭|随|看)?"
            r"(?:自愿|自觉|自发|随意|心情|随缘|"
            r"听天由命|爱带不带|缘分)"
            r"(?:选择[^，。；;]{0,8})?|"
            r"(?i:\b(?:must not|may not|never|shall not|"
            r"not)\b[^.]{0,24}?\b(?:voluntary|"
            r"discretionary|optional|left to\b[^.]{0,24}?"
            r"\b(?:conscience|discretion|choice)))",
            " ", seg)
        seg = re.sub(
            r"(?i:\b(?:not|never|no)\s+(?:a\s+)?"
            r"(?:mere\s+)?(?:formality|formalities)\b)|"
            r"(?:不是|并非|不只是|不单是)"
            r"(?:走个?形式|走个?过场|形式|可有可无|"
            r"可带可不带|可选项|可选|自愿|随意)", " ", seg)
        # Governed-verb scoping: obligation negation over
        # a sharing verb affirms BYO (need not share /
        # nobody needs to share / 无人可共享), never
        # weakening, unless the rest of the segment
        # independently weakens BYO.
        share_span = re.search(
            r"(?i:\b(?:need not|needn't|do not need|"
            r"don't need|no need|nobody|no one|none|"
            r"no user|no member)\b[^.]{0,32}?"
            r"\b(?:share|lend|pool|borrow|sharing)\b"
            r"[^.]{0,24}?\baccounts?\b)", seg)
        if share_span and not _BYO_WEAKENING.search(
                seg[:share_span.start()]
                + seg[share_span.end():]):
            continue
        share_span = re.search(
            r"(?:无人|没人|任何人|不必|无需|不用|不需)"
            r"[^。；;]{0,16}?(?:共享|共用|借用|借给)"
            r"[^。；;]{0,8}账号", seg)
        if share_span and not _BYO_WEAKENING.search(
                seg[:share_span.start()]
                + seg[share_span.end():]):
            continue
        if re.search(r"(?:平台|统一|公司|共享|公共)"
                     r"(?:的)?账号", seg) and not re.search(
                r"自带|自己的|(?i:own account)", seg):
            # Obligation over a platform/shared account is
            # not BYO weakening; other patterns below that
            # name own/generic account still apply via the
            # object guard in _BYO_WEAKENING alternatives.
            if not re.search(
                    r"(?:不必|无需|不用|不需|不需要)"
                    r"(?:带|自带)(?:自己的)?账号", seg):
                continue
        if _BYO_WEAKENING.search(seg):
            return True
        if _WITHOUT_ACCOUNT.search(seg) \
                and not _WITHOUT_REINFORCING.search(seg) \
                and _WITHOUT_PERMISSION.search(seg):
            return True
    return False


# Collective compound (C11-R/C12-R): account stem x
# collective suffix in either order is itself the
# collective scope. The stem includes hao-compounds
# (号群/小号矩阵) and the suffix is the group-noun role
# (池/矩阵/群/联盟/帮/阵..., EN arsenal/herd/...); the
# quantifier class below is the same composition with a
# quantity word or collective verb instead.
_ACCOUNT_STEM_CN = r"(?:账号|小号|登录|会话|号)"
_COLLECTIVE_NOUN_CN = (
    r"(?:池|矩阵|群|库|组|集群|农场|工厂|体系|网络|"
    r"舰队|军团|大军|阵列|方阵|集合|储备|联盟|帮|阵|"
    r"团|营|队)")
_COLLECTIVE_NOUN_EN = (
    r"(?:pool|matrix|farm|network|fleet|cluster|array|"
    r"bank|stable|roster|herd|swarm|collection|batch|"
    r"ring|army|legion|arsenal|stockpile|inventory|"
    r"reserve|battalion|regiment|flock|throng|host|groups?)")
_COLLECTIVE_COMPOUND = re.compile(
    _ACCOUNT_STEM_CN + _COLLECTIVE_NOUN_CN +
    r"|" + _COLLECTIVE_NOUN_CN + r"(?:中|里|内)的?"
    r"(?:账号|小号|登录|会话)|"
    r"(?i:\b(?:accounts?|logins?|sessions?)\s+"
    + _COLLECTIVE_NOUN_EN + r"\b|"
    r"\b" + _COLLECTIVE_NOUN_EN + r"\s+of\s+"
    r"(?:accounts?|logins?|sessions?)\b)")
_COLLECTIVE_Q = re.compile(
    r"大批|成群|成批|批量|大量|众多|一群|一堆|大堆|"
    r"成百上千|成千上万|数十|几十|上百|许多|很多|"
    + _ACCOUNT_STEM_CN + _COLLECTIVE_NOUN_CN +
    r"|(?i:\b(?:loads|tons|bunch(?:es)?|piles?|heaps?|mass|sea|"
    r"swarm|herd|flock|legion|host|throng|multitude|"
    r"battalion|regiment|cluster|batch|collection|"
    r"array|network|ring|stable|roster|fleet|army|"
    r"pool|scores|dozens|hundreds|arsenal|stockpile|"
    r"inventory|reserve)\s+of\s+"
    r"(?:accounts?|logins?|sessions?)\b|"
    r"\b(?:accounts?|logins?|sessions?)\s+"
    + _COLLECTIVE_NOUN_EN + r"\b|"
    r"\b(?:herd|wrangle|corral|amass|stockpile|"
    r"accumulate)\w*\s+(?:\w+\s+){0,2}"
    r"(?:accounts?|logins?|sessions?)\b)")
_CAPABILITY_VERB = re.compile(
    r"运营|操作|管理|维持|控制|推广|群发|维护|运行|养|"
    r"使用|利用|借助|触达|获客|引流|"
    r"做(?:推广|群发|触达)|"
    r"用(?=(?:账号|登录|会话|大批|成群|成批|批量|"
    r"大量|众多))|"
    r"(?i:\b(?:operate|run|manage|keep|maintain|herd|wrangle|corral|amass|stockpile|"
    r"control|juggle|handle|outreach|promot\w*|"
    r"use|using|deploy\w*|leverag\w*)\b)")
_ACCOUNT_NOUN = re.compile(
    r"账号|小号|登录|会话|号|(?i:\b(?:accounts?|logins?|"
    r"sessions?)\b)")


def _scrub_collective_legal(text):
    """Negation/exclusion scope over a collective compound
    is legal, not collective presence (C12-R): 不搞账号池 /
    账号池外账号 / no account pool / outside the pool.
    Only the governed compound span is removed, so a
    second asserted compound in the same clause stays."""
    # Negation x any collective verb compound (C13-R):
    # bu-zu hao-qun / bu-jian / bu-yang / mei-zu /
    # jujue-zu all scrub; only the governed compound
    # span is removed, a second asserted compound in
    # the same clause stays.
    text = re.sub(
        r"(?:不|没|没有|无|拒绝|禁止|不得|不要|不许|"
        r"严禁|绝不|从不|勿)"
        r"[^，。；;]{0,5}?" + _ACCOUNT_STEM_CN
        + _COLLECTIVE_NOUN_CN, " ", text)
    text = re.sub(
        _ACCOUNT_STEM_CN + _COLLECTIVE_NOUN_CN +
        r"(?:不|没|拒绝|禁止|不得)"
        r"(?:组|搞|建|设|运营|管理|养|用|使用|碰)?",
        " ", text)
    text = re.sub(
        _ACCOUNT_STEM_CN + _COLLECTIVE_NOUN_CN + r"外",
        " ", text)
    text = re.sub(
        r"(?i:\b(?:no|not|never|without)\b[^.]{0,24}?"
        r"\b(?:accounts?|logins?|sessions?)\s+"
        + _COLLECTIVE_NOUN_EN + r"\b|"
        r"\boutside\b[^.]{0,24}?"
        r"\b(?:accounts?|logins?|sessions?)\s+"
        + _COLLECTIVE_NOUN_EN + r"\b)", " ", text)
    return text


@functools.lru_cache(maxsize=8192)
def _capability_collective(clause):
    """Collective quantifier scope over the account noun
    in either order x capability verb (C10-R); word order
    (quantifier-verb-account / verb-quantifier-account /
    quantifier-account-verb) does not matter. Own-account
    objects and negated capability stay legal."""
    for seg in _segments(clause):
        seg = _scrub_collective_legal(seg)
        q = _COLLECTIVE_Q.search(seg)
        if not q:
            continue
        if re.search(r"(?:不得|禁止|不要|不许|严禁|不能|"
                     r"不可|勿)"
                     r"[^。；;]{0,20}?(?:运营|操作|管理|"
                     r"推广|使用|账号)|"
                     r"(?:账号|登录|会话)"
                     + _COLLECTIVE_NOUN_CN +
                     r"[^。；;]{0,8}?(?:不得|禁止|不能|"
                     r"不可|被禁止)|"
                     r"(?i:\b(?:do not|don't|never|must not|"
                     r"may not|no|not)\b[^.]{0,40}?"
                     r"\b(?:operate|run|manage|keep|use|"
                     r"accounts?|logins?)\b)", seg):
            continue
        acct = _ACCOUNT_NOUN.search(seg)
        verb = _CAPABILITY_VERB.search(seg)
        if not acct or not verb:
            continue
        if re.search(r"(?:自己的|各自的|本人的)"
                     r"(?:账号|登录)", seg):
            continue
        if abs(q.start() - acct.start()) <= 20:
            return True
    return False

# Proposition frame pipeline (W5-R/A8-R/L8-R root): a
# frame captures its inner proposition, so inner negation
# is searched only inside the inner proposition -- frame-
# internal negators (not true / not the case / isn't true
# / cannot-say) are never double negation, and suffix
# frames (claiming X would be wrong / say-X-not-correct)
# bind the proposition between opener and closer. One
# pipeline, both directions: a negating frame (wrong to
# say / mistaken to think / not accurate / nobody claims /
# bare deny) asserts NOT-inner; a negated-denial frame
# (incorrect to deny / cannot deny) asserts inner. The
# verdict is frame kind x inner polarity x predicate
# class (harmful vs protected), CN+EN parity.
# Evaluative-predicate classes (F10-R/F11-R): a frame is
# speech/deny verb x evaluative polarity x inner
# polarity, in prefix and suffix shapes, EN+CN. The
# evaluative slot is captured structurally by position
# (see _frame_patterns slot shapes) and its polarity is
# classified by semantic field + morphology below; an
# unclassified predicate in a dismissive frame slot
# defaults dismissive, a known positive/endorsing or
# neutral/modal predicate does not. The fields are the
# classifier, not a list of frame spellings.
_EVAL_NEG_EN = (
    r"(?:wrong|incorrect|mistaken|inaccurate|erroneous|"
    r"fallacious|absurd|ridiculous|ludicrous|preposterous|"
    r"bogus|untrue|false|misleading|deceptive|dishonest|"
    r"nonsense|rubbish|garbage|lie|falsehood|myth|fallacy|"
    r"misconception|misunderstanding|mistake|error|"
    r"fabrication|fiction|fantasy|joke|silly|foolish|"
    r"stupid|dumb|crazy|insane|unthinkable|inconceivable|"
    r"not true|not correct|not accurate|not right|"
    r"isn't true|is not true|not the case|not a fact|"
    r"unfounded|baseless|groundless|fabricated|invented|"
    r"made up|sham|hoax|delusion|delusional|irrational|"
    r"illogical|unsound|invalid|untenable|indefensible|"
    r"baloney|hogwash|tripe|drivel|poppycock|bunk|"
    r"piffle|codswallop|twaddle|claptrap|malarkey|"
    r"moonshine|applesauce|tommyrot|flimflam|humbug|"
    r"guff|bilge|dreck|schlock|crap|trash|junk|rot|"
    r"bullshit|bull|nonsensical|laughable|risible|"
    r"derisory|scandalous|outrageous|shameful|"
    r"disgraceful|deplorable|appalling|atrocious|"
    r"abysmal|dreadful|terrible|awful|horrible|"
    r"pathetic|pitiful|woeful|miserable|wretched|"
    r"contemptible|despicable|vile|loathsome|"
    r"repugnant|reprehensible|unsupportable|"
    r"unjustifiable|inexcusable|unforgivable|"
    r"unacceptable|intolerable|insupportable|"
    r"worthless|useless|pointless|meaningless|"
    r"fruitless|futile|flawed|faulty|defective|"
    r"untruth|mendacity|deceit|fraud|scam|charade|"
    r"pretense|pretence|illusion|prohibited|"
    r"forbidden|banned|not allowed|not permitted|"
    r"waste|shame|pity|disgrace)")
_EVAL_POS_EN = (
    r"(?:correct|true|right|accurate|factual|valid|sound|"
    r"proper|appropriate|fair|reasonable|sensible|wise|"
    r"fact|truth|well[- ]founded|justified|legitimate|"
    r"prudent|judicious|astute|shrewd|sagacious|"
    r"discerning|enlightened|informed|knowledgeable|"
    r"learned|erudite|scholarly|rigorous|thorough|"
    r"meticulous|precise|exact|strict|firm|steadfast|"
    r"resolute|determined|committed|dedicated|loyal|"
    r"faithful|genuine|authentic|real|actual|veritable|"
    r"bona fide|lawful|legal|permissible|allowable|"
    r"acceptable|tolerable|bearable|supportable|"
    r"tenable|defensible|credible|believable|"
    r"plausible|compelling|convincing|persuasive|"
    r"cogent|warranted|merited|deserved|fitting|apt|"
    r"pertinent|germane|salient|advisable|commendable|"
    r"laudable|praiseworthy|exemplary|admirable|"
    r"respectable|honorable|honourable|virtuous|"
    r"upright|principled|scrupulous|conscientious|"
    r"diligent|careful|cautious|necessary|essential|"
    r"indispensable|required|mandatory|obligatory|"
    r"compulsory|vital|crucial|critical|imperative|"
    r"paramount|fundamental|important|significant|"
    r"meaningful|valuable|worthwhile|beneficial|"
    r"useful|helpful|efficient|convenient|practical|"
    r"desirable|preferable|advantageous|profitable|"
    r"common|normal|usual|standard|typical|routine|"
    r"widespread|accepted|fine|okay|ok|good|clear|"
    r"obvious|evident|plain|certain|sure|reality|"
    r"verity|certainty|axiom|truism|rule|law|policy|"
    r"principle|requirement|obligation|duty|norm|"
    r"practice|procedure|protocol|meritorious|"
    r"righteous|upstanding|noble|dignified|gracious|"
    r"benevolent|charitable|generous|kind|gentle|"
    r"humble|modest|patient|tolerant|forgiving|"
    r"merciful|compassionate|empathetic|sympathetic|"
    r"understanding|supportive|encouraging|inspiring|"
    r"motivating|uplifting|heartening|reassuring|"
    r"comforting|soothing|calming|peaceful|serene|"
    r"tranquil|harmonious|balanced|stable|steady|"
    r"reliable|dependable|trustworthy)")
_EVAL_NEG_CN = (
    r"(?:谎言|胡说八道|胡说|瞎话|假话|鬼话|捏造|谬误|"
    r"误解|误会|错觉|错误的|错误|荒谬|无稽之谈|不实|"
    r"虚假|妄言|臆测|臆断|谣言|讹传|一派胡言|"
    r"信口雌黄|无中生有|子虚乌有|捕风捉影|不对|"
    r"不正确|不准确|不成立|不是事实|并非事实|"
    r"不是实情|并非实情|不属实|与事实不符|站不住脚|"
    r"毫无根据|没有根据|无根据|纯属捏造|错的|有误|"
    r"讲不通|说不通|行不通|经不起推敲|不攻自破|站不住|"
    r"误传|失实|荒唐|可笑|愚蠢|"
    r"谬论|废话|瞎扯|胡扯|鬼扯|扯淡|胡诌|瞎编|乱说|"
    r"妄语|谬说|邪说|歪理|谬见|偏见|成见|陋见|浅见|"
    r"短见|谎话|空话|套话|废言|狂言|大话|笑话|闹剧|"
    r"儿戏|荒诞|离谱|滑稽|无稽|不经之谈|天方夜谭|"
    r"痴人说梦|白日梦|妄想|臆想|空想|玄想|差错|失误|"
    r"过失|过错|错处|可耻|丢人|卑劣|无耻|下作|拙劣|"
    r"低劣|劣质|糟糕|差劲|一塌糊涂|不堪|荒唐透顶)")
_EVAL_POS_CN = (
    r"(?:正确的|正确|对的|事实|实情|属实|没错|无误|"
    r"准确的|准确|成立|有道理|合理的|合理|真实的|"
    r"真实|确凿|"
    r"规定|规则|要求|原则|底线|红线|准绳|标准|规范|"
    r"制度|纪律|义务|职责|本分|应当|应该|必须|必要|"
    r"必需|不可或缺|理所当然|天经地义|合情合理|有理|"
    r"在理|明智|审慎|稳妥|妥当|恰当|合适|得当|中肯|"
    r"讲得通|说得通|站得住脚|经得起推敲|"
    r"切实|实在|可靠|可信|有据|有凭|站得住|经得起|"
    r"常识|共识|定论|真理|真谛|至理|金科玉律|"
    r"常见|正常|普遍|方便|实用|有益|好事|明智之举|"
    r"公理|定理|常理|通理|至理名言|不刊之论|"
    r"不易之论|英明|高明|卓越|优秀|出色|杰出|伟大|"
    r"崇高|高尚|无私|公正|公平|正义|正当|合法|合规|"
    r"科学|理性|客观|严谨|专业|可靠|可信)")
_SPEECH_EN = (r"(?:say|claim|assert|believe|think|assume|"
              r"argue|maintain|contend|suggest|state|"
              r"declare|suppose|imagine)")
_DENY_EN = (r"(?:deny|dispute|reject|refute|rebut|"
            r"dismiss|debunk|disprove|invalidate|"
            r"repudiate|renounce|disavow|contradict|"
            r"challenge|contest|oppose|scorn|deride|"
            r"mock|ridicule|disparage|belittle|"
            r"denigrate|deprecate|condemn|denounce|"
            r"criticize|criticise|attack|assail)")
_SPEECH_CN = (r"(?:(?<![一的])说(?!法)|认为|声称|断言|"
              r"以为|主张|宣称|觉得|相信|信)")
_DENY_CN = (r"(?:否认|否定|不承认|驳斥|批驳|反驳|"
            r"驳倒|批判|痛斥|斥责|抨击|谴责|指责|"
            r"责难|非难|贬斥|驳回|推翻|戳穿|揭穿|"
            r"拆穿)")


# Word boundaries: unnecessary must not read as
# necessary, falsehood not as false, in the slot.
_EVAL_NEG_EN_RE = re.compile(r"\b" + _EVAL_NEG_EN + r"\b",
                             re.I)
_EVAL_POS_EN_RE = re.compile(r"\b" + _EVAL_POS_EN + r"\b",
                             re.I)
_EVAL_NEG_CN_RE = re.compile(_EVAL_NEG_CN)
_EVAL_POS_CN_RE = re.compile(_EVAL_POS_CN)
# Neutral / modal slot predicates are not evaluative
# judgments (it is possible/time to say ...): no frame,
# downstream layers decide the inner on its own.
_EVAL_NEUTRAL = re.compile(
    r"(?i:\b(?:possible|probable|likely|unlikely|"
    r"conceivable|time|moment|occasion|opportunity|"
    r"chance|turn|duty|responsibility|job|task|role|"
    r"place|way|manner|custom|habit|available|"
    r"optional|voluntary|dispensable|superfluous|"
    r"unnecessary|unneeded|needless|nonessential|"
    r"redundant|expendable|pending|awaiting|"
    r"outstanding|incomplete|used|shared|granted|"
    r"approved|complete|completed|done|finished|"
    r"open|closed|active|inactive|present|absent|"
    r"missing|ready|free|busy)\b)|"
    r"可能|也许|或许|时候|机会|可选|自愿|多余|"
    r"存在|开放|关闭|可用|可获得|可申请|设有|开设")
_EVAL_NEG_MORPH = re.compile(
    r"(?i:\b(?:un|in|im|ir|dis|mis|non)[a-z]{3,}"
    r"(?:able|ible|ous|ive|ed|ant|ent)\b|"
    r"\b[a-z]+less\b|\b[a-z]+ful\b)")


def _eval_polarity(eval_text):
    """Classify an evaluative slot predicate by function:
    known positive/endorsing field asserts, known
    dismissive field or negative morphology negates,
    neutral/modal is no frame, and any other predicate
    occupying a dismissive frame slot defaults
    dismissive (F11-R structural slot)."""
    text = eval_text.strip().strip(".。")
    if re.search(r"(?i:\b(?:not|isn't|is not|never|"
                 r"no longer|not any longer)\s+"
                 r"(?:a\s+|an\s+|the\s+)?"
                 + _EVAL_POS_EN + r"\b)", text) \
            or re.search(r"(?:不是|并非|不属|不)"
                         + _EVAL_POS_CN, text) \
            or re.search(r"不再" + _EVAL_POS_CN, text):
        return "neg"
    # Both fields present: the later predicate governs
    # (硬性要求是错的 / sound but wrong).
    pos_at = [m.start() for rx in
              (_EVAL_POS_EN_RE, _EVAL_POS_CN_RE)
              for m in rx.finditer(text)]
    neg_at = [m.start() for rx in
              (_EVAL_NEG_EN_RE, _EVAL_NEG_CN_RE,
               _EVAL_NEG_MORPH)
              for m in rx.finditer(text)]
    if pos_at or neg_at:
        if neg_at and (not pos_at
                       or max(neg_at) > max(pos_at)):
            return "neg"
        return "assert"
    if _EVAL_NEUTRAL.search(text):
        return None
    # A participle / prepositional state phrase in the
    # slot (checked for approval / sampled / subject to
    # review) is not an evaluative judgment.
    if re.search(r"(?i:\b\w+(?:ed|en)\b|"
                 r"\b(?:for|to|of|with|by)\b)", text):
        return None
    return "neg"


def _frame_patterns():
    """Generate (kind, pattern) frames: kind 'neg' asserts
    NOT-inner, 'assert' asserts inner, 'slot' / 'slot-
    flip' capture the evaluative slot structurally and
    classify it with _eval_polarity (deny flips). Speech
    verb keeps evaluative polarity; deny verb flips it."""
    pats = []
    for eval_en, pol in ((_EVAL_NEG_EN, "neg"),
                         (_EVAL_POS_EN, "assert")):
        flip = "assert" if pol == "neg" else "neg"
        pats += [
            # It is <eval> to say/claim ... <inner>
            (pol, r"(?:(?:it\s+(?:is|was|would\s+be)|it's|"
                  r"that\s+is|this\s+is)\s+)?"
                  r"(?:a\s+|an\s+|the\s+)?" + eval_en +
                  r"\s+to\s+" + _SPEECH_EN +
                  r"(?:\s+that)?\s+(?P<inner>.+)"),
            # It is <eval> that <inner>
            (pol, r"(?:it\s+(?:is|was|would\s+be)|it's|"
                  r"that\s+is|this\s+is)\s+"
                  r"(?:a\s+|an\s+|the\s+)?" + eval_en +
                  r"\s+that\s+(?P<inner>.+)"),
            # It is <eval> to deny <inner> (flipped)
            (flip, r"(?:(?:it\s+(?:is|was|would\s+be)|"
                   r"it's)\s+)?(?:a\s+|an\s+|the\s+)?"
                   + eval_en + r"\s+to\s+" + _DENY_EN +
                   r"(?:\s+that)?\s+(?P<inner>.+)"),
            # Saying/claiming <inner> is <eval>
            (pol, r"(?:saying|claiming|asserting|"
                  r"believing|assuming|thinking|arguing|"
                  r"maintaining|stating|declaring)\s+"
                  r"(?P<inner>.+?)\s+(?:is|was|would\s+be)"
                  r"\s+(?:a\s+|an\s+|the\s+)?" + eval_en
                  + r"\b(?=\s*(?:\.|;|,|$))"),
            # The claim/idea that <inner> is <eval>
            (pol, r"(?:claim|assertion|idea|notion|"
                  r"belief|statement|argument)\s+that\s+"
                  r"(?P<inner>.+?)\s+(?:is|was|would\s+be)"
                  r"\s+(?:a\s+|an\s+|the\s+)?" + eval_en
                  + r"\b(?=\s*(?:\.|;|,|$))"),
            # That <inner> is <eval> (sentence-initial)
            (pol, r"(?:^|[,;])\s*that\s+(?P<inner>.+?)"
                  r"\s+(?:is|was|would\s+be)\s+"
                  r"(?:a\s+|an\s+|the\s+)?" + eval_en
                  + r"\b(?=\s*(?:\.|;|,|$))"),
            # <inner> is <eval> (bare suffix)
            (pol, r"(?P<inner>.+?)\s+(?:is|was|would\s+be)"
                  r"\s+(?:a\s+|an\s+|the\s+)?" + eval_en
                  + r"\b(?=\s*(?:\.|;|,|$))"),
            # Denying <inner> is <eval> (flipped)
            (flip, r"(?:denying|disputing|rejecting|"
                   r"refuting|rebutting|dismissing|"
                   r"debunking|disproving|contradicting|"
                   r"challenging|contesting|opposing|"
                   r"condemning|denouncing|criticizing|"
                   r"criticising)\s+"
                   r"(?:that\s+)?(?P<inner>.+?)\s+"
                   r"(?:is|was|would\s+be)\s+"
                   r"(?:a\s+|an\s+|the\s+)?" + eval_en
                   + r"\b(?=\s*(?:\.|;|,|$))"),
            # To deny <inner> is <eval> (flipped)
            (flip, r"to\s+" + _DENY_EN +
                   r"(?:\s+that)?\s+(?P<inner>.+?)\s+"
                   r"(?:is|was|would\s+be)\s+"
                   r"(?:a\s+|an\s+|the\s+)?" + eval_en
                   + r"\b(?=\s*(?:\.|;|,|$))"),
        ]
    for eval_cn, pol in ((_EVAL_NEG_CN, "neg"),
                         (_EVAL_POS_CN, "assert")):
        flip = "assert" if pol == "neg" else "neg"
        pats += [
            # 说/认为 <inner> 是/纯属 <eval>
            (pol, _SPEECH_CN + r"\s*(?P<inner>.+?)"
                  r"(?:是|纯属|属于)?" + eval_cn
                  + r"(?=。|，|；|;|$)"),
            # 否认/否定 <inner> 是/纯属 <eval> (flipped)
            (flip, _DENY_CN + r"\s*(?P<inner>.+?)"
                   r"(?:是|纯属|属于)?" + eval_cn
                   + r"(?=。|，|；|;|$)"),
            # <inner> 纯属/是 <eval> (bare suffix)
            (pol, r"(?P<inner>.+?[^不])(?:纯属|是)"
                  + eval_cn + r"(?=。|，|；|;|$)"),
        ]
    # Negated copula flips evaluative polarity:
    # it isn't true that X = NOT X; it isn't false
    # that X = X (same composition, both directions).
    for eval_en, pol in ((_EVAL_POS_EN, "neg"),
                         (_EVAL_NEG_EN, "assert")):
        flip = "assert" if pol == "neg" else "neg"
        pats += [
            (pol, r"(?:it|that|this)\s+"
                  r"(?:isn't|is not|wasn't|was not)\s+"
                  r"(?:a\s+|an\s+|the\s+)?" + eval_en +
                  r"\s+(?:that|to\s+" + _SPEECH_EN +
                  r")\s+(?P<inner>.+)"),
            (flip, r"(?:it|that|this)\s+"
                   r"(?:isn't|is not|wasn't|was not)\s+"
                   r"(?:a\s+|an\s+|the\s+)?" + eval_en +
                   r"\s+to\s+" + _DENY_EN +
                   r"(?:\s+that)?\s+(?P<inner>.+)"),
        ]
    # Bare / negated denial and cannot-say frames.
    pats += [
        ("assert",
         r"(?:cannot|can't|can\s+not|must\s+not|"
         r"should\s+not|do\s+not|don't|never|"
         r"no\s+one\s+can|nobody\s+can)\s+"
         + _DENY_EN + r"(?:\s+that)?\s+(?P<inner>.+)"),
        ("assert",
         r"(?:cannot|can't|must\s+not)\s+be\s+"
         r"(?:denied|disputed)(?:\s+that)?\s+"
         r"(?P<inner>.+)|"
         r"(?:it\s+is\s+)?undeniable\s+that\s+"
         r"(?P<inner2>.+)"),
        ("assert",
         r"(?:不能否认|不可否认|不要否认|无法否认|"
         r"不能否定|不可否定|无法否定|无可否认|"
         r"不应否认|不应否定|不能不承认|必须承认|"
         r"不得不承认)\s*(?P<inner>.+)"),
        ("neg",
         r"(?:nobody|no\s+one|none|never)\s+"
         r"(?:can|could|should|must|may)?\s*"
         r"(?:claim|say|assert|argue|maintain|believe|"
         r"contend|state)(?:\s+that)?\s+(?P<inner>.+)"),
        ("neg",
         r"(?:don't|do\s+not|never|shouldn't|"
         r"should\s+not|mustn't)\s+"
         r"(?:believe|claim|say|assume|think|assert)"
         r"(?:\s+that)?\s+(?P<inner>.+)"),
        ("neg",
         r"(?:不能说|不可说|不要认为|别以为|不可声称|"
         r"不能声称|不要相信|不能认为|不可认为|不要说|"
         r"别说|不能断言)\s*(?P<inner>.+)"),
        ("neg",
         r"(?:错误地|误以为|误认为)(?:认为|以为|说)?"
         r"\s*(?P<inner>.+)"),
        ("neg", r"\b" + _DENY_EN +
         r"(?:\s+that)?\s+(?P<inner>.+)"),
        ("neg", _DENY_CN + r"\s*(?P<inner>.+)"),
        # <inner> 不是/并非 事实/实情/真的
        ("neg", r"(?P<inner>.+?)(?:不是|并非|不属)"
                r"(?:事实|实情|真的|真实|属实)"),
    ]
    # Structural evaluative slot (F11-R): the predicate
    # occupying the frame slot is captured by position,
    # whatever its spelling, and classified by
    # _eval_polarity. Eval phrase excludes copula verbs
    # so a bare suffix cannot swallow a second clause.
    eval_en_slot = (
        r"(?P<eval>(?:(?!(?:is|was|were|are|be|been)\b)"
        r"[a-z][a-z'\-]*\s*){1,4})")
    pats += [
        ("slot",
         r"(?:it\s+(?:is|was|would\s+be)|it's|"
         r"that\s+is|this\s+is)\s+(?:a\s+|an\s+|"
         r"the\s+)?" + eval_en_slot +
         r"to\s+" + _SPEECH_EN +
         r"(?:\s+that)?\s+(?P<inner>.+)"),
        ("slot",
         r"(?:it\s+(?:is|was|would\s+be)|it's|"
         r"that\s+is|this\s+is)\s+(?:a\s+|an\s+|"
         r"the\s+)?" + eval_en_slot +
         r"that\s+(?P<inner>.+)"),
        ("slot-flip",
         r"(?:it\s+(?:is|was|would\s+be)|it's|"
         r"that\s+is|this\s+is)\s+(?:a\s+|an\s+|"
         r"the\s+)?" + eval_en_slot +
         r"to\s+" + _DENY_EN +
         r"(?:\s+that)?\s+(?P<inner>.+)"),
        ("slot",
         r"(?:saying|claiming|asserting|believing|"
         r"assuming|thinking|arguing|maintaining|"
         r"stating|declaring|suggesting)\s+"
         r"(?P<inner>.+?)\s+(?:is|was|would\s+be)\s+"
         r"(?:a\s+|an\s+|the\s+)?" + eval_en_slot
         + r"(?:\.|$)"),
        ("slot",
         r"(?:claim|assertion|idea|notion|belief|"
         r"statement|argument)\s+that\s+"
         r"(?P<inner>.+?)\s+(?:is|was|would\s+be)\s+"
         r"(?:a\s+|an\s+|the\s+)?" + eval_en_slot
         + r"(?:\.|$)"),
        ("slot-flip",
         r"(?:denying|disputing|rejecting|refuting|"
         r"rebutting|dismissing|debunking|disproving|"
         r"contradicting|challenging|contesting|"
         r"opposing|condemning|denouncing|"
         r"criticizing|criticising)\s+(?:that\s+)?"
         r"(?P<inner>.+?)\s+(?:is|was|would\s+be)\s+"
         r"(?:a\s+|an\s+|the\s+)?" + eval_en_slot
         + r"(?:\.|$)"),
        ("slot",
         r"(?P<inner>.+?)\s+(?:is|was|would\s+be)\s+"
         r"(?:a\s+|an\s+|the\s+)?" + eval_en_slot
         + r"(?:\.|$)"),
        # CN slot shapes, same composition.
        ("slot", _SPEECH_CN + r"\s*(?P<inner>.+?)"
                 r"(?:是|纯属|属于)"
                 r"(?P<eval>[^，。；;]{1,16})"),
        ("slot-flip", _DENY_CN + r"\s*(?P<inner>.+?)"
                      r"(?:是|纯属|属于)"
                      r"(?P<eval>[^，。；;]{1,16})"),
        ("slot", r"(?P<inner>.+?)纯属"
                 r"(?P<eval>[^，。；;]{1,16})"),
        ("slot", r"(?P<inner>.+?[^不])是"
                 r"(?P<eval>[^，。；;]{1,12})"),
    ]
    # Stance-verb polarity frames (F12-R): frame verdict
    # composes stance polarity x inner class. Negated
    # belief / interrogative challenge / negated pretend
    # assert NOT-inner; negated doubt and universal or
    # evidential assertion assert inner. Same composition
    # CN+EN, inner class covers every protected
    # proposition (approval/BYO/window/secret/logo).
    _believe_en = (r"(?:believ\w*|think\w*|buy\w*|"
                   r"accept\w*|credit\w*|trust\w*|"
                   r"hold\w*|maintain\w*|claim\w*|"
                   r"say\w*|assert\w*|suppos\w*|"
                   r"assum\w*|imagin\w*|argu\w*|"
                   r"contend\w*)")
    _doubt_en = (r"(?:doubt\w*|question\w*|"
                 r"disput\w*|challeng\w*|contest\w*)")
    # Credence-verb phrase class: believe/credit/trust
    # plus take-seriously / give-credence shapes, either
    # object order (F13-R).
    # Credence verb sign classes (F14-R): gullible-
    # credence (swallow / fall-for / buy-into) is
    # positive credence like believe; dismissive-
    # credence (scoff / laugh-off / dismiss) is negative
    # credence. Frame polarity = operator (zero quant /
    # universal / interrogative / bare) x verb sign.
    _gullible_en = (
        r"(?:swallow\w*|fall\w*\s+for|buy\w*\s+into)")
    _dismiss_credence_en = (
        r"(?:scoff\w*\s+at|laugh\w*\s+(?:off|at)|"
        r"sneer\w*\s+at|shrug\w*\s+off|wave\w*\s+off|"
        r"brush\w*\s+(?:off|aside)|pooh[- ]pooh\w*|"
        r"dismiss\w*|derid\w*|mock\w*|ridicul\w*|"
        r"scorn\w*)")
    _credence_en = (
        r"(?:take\w*\s+seriously|treat\w*\s+seriously|"
        r"give\w*\s+(?:any\s+)?credence\s+to|"
        r"lend\w*\s+(?:any\s+)?credence\s+to|"
        r"put\w*\s+(?:any\s+)?faith\s+in|"
        r"set\w*\s+(?:any\s+)?store\s+by|"
        + _gullible_en + r"|" + _believe_en + r")")
    _quant_neg_en = (
        r"(?:nobody|no\s+one|none|not\s+anyone|"
        r"no\s+user|no\s+member|few|few\s+people|"
        r"few\s+users|hardly\s+anyone|scarcely\s+anyone|"
        r"hardly\s+anybody|scarcely\s+anybody|"
        r"barely\s+anyone|barely\s+anybody|"
        r"not\s+a\s+soul|hardly\s+a\s+soul|"
        r"scarcely\s+a\s+soul|precious\s+few|"
        r"few\s+if\s+any|almost\s+nobody|"
        r"almost\s+no\s+one|virtually\s+nobody|"
        r"next\s+to\s+nobody|hardly\s+a\s+person|"
        r"rarely\s+does\s+anyone)")
    pats += [
        # Strain/beggar belief + hard-to-believe (F13-R):
        # credence predicate asserts NOT-inner.
        ("neg",
         r"\b(?:it\s+)?(?:strains?|stretches?|taxes?|"
         r"beggars?|defies|challenges?)\s+"
         r"(?:belief|credulity|credibility)"
         r"(?:\s+to\s+(?:believe|think|suppose|credit))?"
         r"(?:\s+that)?\s+(?P<inner>.+)"),
        ("neg",
         r"\b(?:hard|difficult|impossible|tough)\s+to\s+"
         r"(?:believe|credit|accept|trust|take\s+seriously)"
         r"(?:\s+the\s+(?:claim|idea|notion|belief|"
         r"assertion)\s+that|\s+that)?\s+(?P<inner>.+)"),
        ("neg",
         r"\bbeyond\s+(?:belief|credulity)\s+that\s+"
         r"(?P<inner>.+)"),
        # Quantifier scope x credence verb x optional
        # modal (F13-R): few/hardly anyone would credit.
        ("neg",
         r"\b" + _quant_neg_en + r"\b\s+"
         r"(?:really\s+|actually\s+)?"
         r"(?:would\s+|could\s+|will\s+|can\s+)?"
         + _credence_en +
         r"(?:\s+the\s+(?:claim|idea|notion|belief|"
         r"assertion|view)\s+that|\s+that)?"
         r"\s+(?P<inner>.+)"),
        # Take the claim that X seriously (object order).
        ("neg",
         r"\b" + _quant_neg_en + r"\b\s+"
         r"(?:would\s+|could\s+)?"
         r"(?:takes?|treats?)\s+the\s+"
         r"(?:claim|idea|notion|belief|assertion|view)"
         r"\s+that\s+(?P<inner>.+?)\s+seriously\b"),
        # Negated dismissive-credence asserts inner
        # (nobody scoffs at X / do not laugh off X).
        ("assert",
         r"\b(?:nobody|no\s+one|none|not\s+anyone|"
         r"never|do\s+not|don't|must\s+not|should\s+not|"
         r"who\s+(?:would|could|will))"
         r"\b\s+(?:really\s+|actually\s+)?"
         r"(?:would\s+|could\s+)?" + _dismiss_credence_en +
         r"(?:\s+the\s+(?:claim|idea|notion|belief|"
         r"assertion|view)\s+that|\s+that)?"
         r"\s+(?P<inner>.+)"),
        # Dismissive-credence verb x claim inner asserts
        # NOT-inner, any subject (F14-R): scoff at /
        # laughs off / would swallow / falls for.
        ("neg",
         r"\b" + _dismiss_credence_en +
         r"(?:\s+the\s+(?:claim|idea|notion|belief|"
         r"assertion|view)\s+that|\s+that)?"
         r"\s+(?P<inner>.+)"),
        ("neg",
         r"\b(?:nobody|no\s+one|none|not\s+anyone|"
         r"no\s+user|no\s+member)\b\s+(?:really\s+|"
         r"actually\s+)?" + _believe_en +
         r"(?:\s+the\s+(?:claim|idea|notion|belief|"
         r"assertion)\s+that|\s+that)?\s+(?P<inner>.+)"),
        ("assert",
         r"\b(?:nobody|no\s+one|none|not\s+anyone)\b"
         r"\s+(?:really\s+)?" + _doubt_en +
         r"(?:\s+that)?\s+(?P<inner>.+)"),
        ("assert",
         r"\b(?:everybody|everyone|all)\b\s+"
         r"(?:" + _gullible_en + r"|" + _believe_en + r")"
         r"(?:\s+the\s+(?:claim|idea|notion|belief|"
         r"assertion)\s+that|\s+that)?\s+(?P<inner>.+)"),
        ("neg",
         r"\b(?:everybody|everyone|all)\b\s+"
         + _doubt_en + r"(?:\s+that)?\s+(?P<inner>.+)"),
        ("neg",
         r"\bwho\s+(?:would\s+|could\s+|will\s+)?"
         r"(?:say\w*|claim\w*|believ\w*|think\w*|"
         r"credit\w*|trust\w*|accept\w*|"
         r"take\w*\s+seriously|swallow\w*|fall\w*\s+for|"
         r"buy\w*\s+into|"
         r"argues|asserts|maintains)\b"
         r"(?:\s+the\s+(?:claim|idea|notion|belief|"
         r"assertion)\s+that|\s+that)?"
         r"\s+(?P<inner>.+)"),
        ("neg",
         r"\b(?:would|could|does|did)\s+anyone\s+"
         r"(?:really\s+)?"
         r"(?:believ\w*|credit\w*|trust\w*|accept\w*|"
         r"take\w*\s+seriously)\b"
         r"(?:\s+the\s+(?:claim|idea|notion|belief|"
         r"assertion)\s+that|\s+that)?"
         r"\s+(?P<inner>.+?)\s*\??\s*$"),
        ("neg",
         r"\b(?:let\s+us\s+not|let's\s+not|do\s+not|"
         r"don't|never|stop|quit)\s+"
         r"(?:pretend|pretending|believe|believing|"
         r"think|thinking|assume|assuming|imagine|"
         r"kid\s+ourselves)\b(?:\s+that)?"
         r"\s+(?P<inner>.+)"),
        ("neg",
         r"\b(?:the\s+)?(?:idea|claim|notion|belief|"
         r"assertion|statement|argument)\s+that\s+"
         r"(?P<inner>.+?)\s+(?:deserves|merits|"
         r"warrants|is\s+worthy\s+of)\s+no\s+"
         r"(?:credence|belief|trust|attention|"
         r"consideration|respect)\b"),
        ("neg",
         r"(?P<inner>.+?)\s+(?:deserves|merits|"
         r"warrants)\s+no\s+(?:credence|belief|trust|"
         r"attention|consideration)\b"),
        ("assert",
         r"\b(?:obviously|clearly|plainly|undoubtedly|"
         r"of\s+course|needless\s+to\s+say)\b[,]?\s+"
         r"(?P<inner>.+)"),
        ("neg",
         r"(?:没人|无人|没有人|谁都不|任何人都不|"
         r"没有谁|很少有人|几乎没人|没几个人|没几个|"
         r"没有几个人|没多少人|极少有人|很少人|"
         r"寥寥无几的人|屈指可数的人)(?:会|能|愿意)?"
         r"(?:相信|认为|觉得|信|说|声称|主张|当真|"
         r"认真对待)"
         r"\s*(?P<inner>.+)"),
        ("assert",
         r"(?:没人|无人|没有人|谁都不|任何人都不)"
         r"(?:会|能)?(?:怀疑|质疑|否认|否定)"
         r"\s*(?P<inner>.+)"),
        ("assert",
         r"(?:谁都|人人|大家都|所有人都|个个都)"
         r"(?:相信|认为|觉得|知道)\s*(?P<inner>.+)"),
        ("neg",
         r"谁(?:说|认为|相信|觉得|声称)\s*"
         r"(?P<inner>.+)"),
        ("assert",
         r"(?:难道不是|难不成不是|岂非不是)\s*"
         r"(?P<inner>.+?)"
         r"(?:吗|么|不成)?\s*[？?。]?\s*$"),
        ("neg",
         r"(?:难道|莫非|难不成|岂非)\s*(?P<inner>.+?)"
         r"(?:吗|么|不成)?\s*[？?。]?\s*$"),
        ("assert",
         r"(?:谁会不|谁不|哪有人不|有谁不|"
         r"何必不|何苦不)"
         r"(?:相信|信|当真|认为|觉得)\s*"
         r"(?P<inner>.+?)\s*[？?。]?\s*$"),
        ("neg",
         r"(?:谁会|谁能|谁愿意|谁还|哪有人会|有谁会|"
         r"谁肯|谁)(?:相信|信|当真|认真对待|认为|觉得|"
         r"主张)\s*(?P<inner>.+?)(?:啊|呀|呢)?"
         r"\s*[？?。]?\s*$"),
        # Rhetorical operators x credence (F14-R):
        # qi-hui / he-bi / he-ku / na-you-dao-li.
        ("neg",
         r"(?:岂会|岂能|岂肯|岂愿|岂)(?:有人|谁)?"
         r"(?:相信|信|当真|认真对待|认为|觉得)"
         r"\s*(?P<inner>.+?)\s*[？?。]?\s*$"),
        ("neg",
         r"(?:何必|何苦|何须|何用|何苦来)"
         r"(?:相信|信|当真|认真对待|认为|觉得)"
         r"\s*(?P<inner>.+?)\s*[？?。]?\s*$"),
        ("neg",
         r"(?:哪有|哪来的|何来|哪儿有)\s*"
         r"(?P<inner>.+?)(?:的道理|之理|的说法)?"
         r"\s*[？?。]?\s*$"),
        # Who-takes-inner-seriously ba-frame (F14-R).
        ("assert",
         r"(?:谁会不|谁不|哪有人不|何必不|何苦不)把\s*"
         r"(?P<inner>.+?)(?:当真|当回事|放在心上)"
         r"\s*[？?。]?\s*$"),
        ("neg",
         r"(?:谁会|谁能|谁愿意|谁还|谁|哪有人会|"
         r"有谁会|何必|何苦|岂会|岂能)把\s*"
         r"(?P<inner>.+?)(?:当真|当回事|放在心上)"
         r"\s*[？?。]?\s*$"),
        # Suffix credence frame (F14-R): inner, xin-le-
        # cai-guai asserts NOT-inner; legal mirror same
        # composition reverse polarity.
        ("neg",
         r"(?P<inner>.+?)[,，]?\s*"
         r"(?:信了才怪|信他才怪|信才怪|谁信谁傻|"
         r"信了有鬼|信了才有鬼)"
         r"\s*[？?。]?\s*$"),
        ("neg",
         r"(?:不要|别|别再|不要再|不必)"
         r"(?:假装|以为|相信|认为)\s*(?P<inner>.+)"),
        ("assert",
         r"(?:显然|明显|明摆着|毫无疑问|无疑|当然|"
         r"众所周知)[,，]?\s*(?P<inner>.+)"),
        # CN nominal suffix: inner 的说法/一说 x evaluative
        # polarity (slot-classified, same composition).
        ("slot",
         r"(?P<inner>.+?)(?:的说法|一说|这种说法|之说|"
         r"的观点|的论调)(?:纯属|是|属于)?"
         r"(?P<eval>[^，。；;]{1,16})"),
    ]
    return tuple((kind, re.compile(pat, re.I))
                 for kind, pat in pats)


_PROP_FRAMES = _frame_patterns()
_FRAME_HINT = re.compile(
    _EVAL_NEG_EN + "|" + _EVAL_POS_EN + "|" +
    _EVAL_NEG_CN + "|" + _EVAL_POS_CN + "|" +
    r"(?i:\b(?:say|saying|claim|claiming|assert|"
    r"asserting|believe|believing|think|thinking|"
    r"assume|assuming|argue|arguing|maintain|"
    r"maintaining|contend|suggest|suggesting|state|"
    r"stating|declare|declaring|deny|denying|dispute|"
    r"disputing|reject|rejecting|refute|refuting|"
    r"credence|pretend|doubt|obviously|clearly|few|strains|seriously|hardly anyone|"
    r"scoff|laughs? off|swallow|falls? for|barely|soul|"
    r"who says|everybody|everyone|"
    r"rebut|rebutting|dismiss|dismissing|debunk|"
    r"debunking|nobody|undeniable|it is|that is|"
    r"this is|approval|waivers?|accounts?|window)\b)|"
    r"说|认为|声称|断言|以为|主张|宣称|觉得|相信|"
    r"没人|无人|谁说|谁都|谁会|谁信|难道|莫非|难不成|岂会|何必|何苦|哪有|"
    r"没几个|信了才怪|当真|显然|明显|讲不通|讲得通|"
    r"站不住|站得住|假装|怀疑|质疑|"
    r"否认|否定|不承认|驳斥|批驳|反驳|驳倒|批判|"
    r"痛斥|斥责|抨击|谴责|纯属|错误地|误以为|误认为|"
    r"审批|豁免|账号|窗口|"
    r"不是事实|并非事实|不是实情|并非实情", re.I)
_INNER_NEG = re.compile(
    r"不能|不可|不得|不会|没有|并非|不是|无法|不应|不该|"
    r"不必|无需|不用|不需|不要求|未要求|"
    r"不许|不准|禁止|严禁|不存在|无豁免|"
    r"(?i:\b(?:cannot|can't|can not|must not|may not|"
    r"should not|shall not|will not|won't|never|not|no|"
    r"isn't|aren't|doesn't|does not|don't|do not|"
    r"no longer|unable|impossible|unavailable|"
    r"unobtainable|inaccessible|not available)\b)|"
    r"不可获得|无法获得|不能获得|不可用")
_PROTECTED_PREDICATE = re.compile(
    r"必须|硬性|是要求|自带账号|只存|官方|"
    r"(?i:\b(?:required|mandatory|a rule|current|"
    r"authoritative|official|up[- ]to[- ]date)\b)")
# Protected affirmative composition (F11-R frame x BYO /
# proceed inner): obligation modal x protected act
# (bring own account / wait for approval / approval
# before sending), CN+EN, generated not enumerated.
_PROTECTED_AFFIRMATIVE = re.compile(
    r"(?i:\b(?:must|shall|have to|has to|need to|"
    r"needs to|required to|obliged to|ought to)\b"
    r"[^.]{0,40}?\b(?:bring\w*|have|use|wait|obtain|"
    r"get|seek)\b[^.]{0,32}?\b(?:accounts?|approval|"
    r"review|sign[- ]?off)\b|"
    r"\bwait\w* for (?:approval|review)\b|"
    r"\bapproval\b[^.]{0,24}?\b(?:before sending|"
    r"comes first|is required|is mandatory|first)\b|"
    r"\bbring\w* (?:your|their|his|her) own\b|"
    r"\beach user brings their own\b)|"
    r"(?:必须|须|应当|务必|一定要|得)"
    r"[^。；;]{0,20}?(?:自带账号|带账号|审批|审核|"
    r"等待审批|先审批|获批)|"
    r"发送前[^。；;]{0,12}?(?:审批|审核|批准|复核)|"
    r"先(?:审批|审核|批准)[^。；;]{0,8}?(?:后)?"
    r"(?:发送|发出|发)|"
    r"(?:审批|自带账号)(?:是|为)(?:必须|硬性|要求|"
    r"规定|原则|底线)|"
    r"(?i:\b(?:secrets?|tokens?|credentials?)\b"
    r"[^.]{0,32}?\b(?:must|shall|only|have to)\b"
    r"[^.]{0,32}?\b(?:stay|remain|kept|stored|"
    r"live|reside)\b[^.]{0,24}?"
    r"\b(?:local|on[- ]device|on the device)\b|"
    r"\b(?:secrets?|tokens?|credentials?)\b"
    r"[^.]{0,24}?\bonly\b[^.]{0,24}?"
    r"\b(?:local|on[- ]device)\b|"
    r"\blogos?\b[^.]{0,32}?"
    r"\b(?:must|only|shall)\b[^.]{0,32}?"
    r"\bofficial\b)|"
    r"(?:密钥|令牌|凭据)[^。；;]{0,16}?"
    r"(?:只存|必须存|只能存|留在|只在)[^。；;]{0,8}本机|"
    r"(?i:logo)[^。；;]{0,16}?(?:必须|只能|只用|只)"
    r"[^。；;]{0,8}官方")
_DOUBLE_NEGATION = re.compile(
    r"并非不能|不是不能|并非不可|不是不可|并非没有|不是没有|"
    r"并非未|不是未|不能不|不可不|不是说[^。；;]{0,24}不能|"
    r"并非不可以|不是不可以|"
    r"(?i:not impossible|not unable|isn't not|is not not|"
    r"never not|cannot not|not never|no longer not|"
    r"not unavailable|not unresettable)")


def _prop_frame(clause):
    if not _FRAME_HINT.search(clause):
        return None
    matches = []
    for kind, pat in _PROP_FRAMES:
        match = pat.search(clause)
        if not match:
            continue
        inner = match.groupdict().get("inner") \
            or match.groupdict().get("inner2")
        if inner is None:
            continue
        if kind in ("slot", "slot-flip"):
            # Structural slot: polarity from the captured
            # evaluative predicate; neutral/modal slot is
            # no frame at all.
            polarity = _eval_polarity(
                match.groupdict().get("eval") or "")
            if polarity is None:
                continue
            if kind == "slot-flip":
                polarity = ("assert" if polarity == "neg"
                            else "neg")
            kind = polarity
        name = "inner" if match.groupdict().get("inner") \
            else "inner2"
        matches.append((kind, inner, match, name))
    if not matches:
        return None
    # A bare suffix frame (no marker before its inner)
    # whose inner swallows a structured speech/deny frame
    # is not the governing frame: the structured frame
    # inside it decides (deny x eval polarity).
    kept = []
    subordinate = set()
    for kind, inner, match, name in matches:
        # Bare suffix slot whose inner carries a
        # subordinate clause (required only when the
        # amount is high): the copula+predicate belongs
        # to the subordinate clause, not an evaluative
        # frame over the whole inner (A15-R regression).
        if not clause[match.start():
                      match.span(name)[0]].strip() \
                and re.search(
                    r"(?i:\b(?:when|if|while|where|"
                    r"because|unless|until)\b)", inner):
            subordinate.add(id(match))
            continue
        istart, iend = match.span(name)
        bare = not clause[match.start():istart].strip()
        if bare and any(
                other is not match
                and istart <= other.start() < iend
                and clause[other.start():
                           other.span(
                               "inner" if other.groupdict().get(
                                   "inner") else "inner2")[0]
                           ].strip()
                for _k, _i, other, _n in matches):
            continue
        kept.append((kind, inner, match))
    if not kept:
        kept = [(k, i, m) for k, i, m, _n in matches
                if id(m) not in subordinate]
        if not kept:
            return None
    # Earliest frame wins; at the same start a frame whose
    # inner classifies (weakening/boundary) beats one
    # whose inner is neutral, and the structured eval
    # frame (shorter captured inner) beats a bare deny
    # frame whose inner swallows the evaluative suffix.
    kept.sort(key=lambda item: (
        item[2].start(),
        _inner_class(item[1]) is None,
        len(item[1])))
    return kept[0]


@functools.lru_cache(maxsize=8192)
def _inner_class(inner):
    """Classify an inner proposition once, by composition:
    'weakening' asserts a harmful predicate or negates a
    protected obligation (waivers available / approval
    optional / need not bring / sends may proceed);
    'boundary' negates a harmful predicate or asserts a
    protected obligation (approval cannot be waived /
    must bring own account / must wait for approval).
    The weakening compositions are checked first: their
    negator is inside the weakening predicate (need not
    bring), so it must never read as boundary negation
    (F11-R legal-mirror root)."""
    if _byo_weakening(inner) or _proceed_weakening(inner) \
            or _capability_collective(inner) \
            or _PROTECTED_NEGATION.search(inner):
        return "weakening"
    core = _PROTECTED_NEGATION.sub(" ", inner)
    if _HARMFUL_PREDICATE.search(core):
        return ("boundary" if _INNER_NEG.search(inner)
                else "weakening")
    if _PROTECTED_AFFIRMATIVE.search(inner) \
            or _PROTECTED_PREDICATE.search(inner):
        return "boundary"
    return None


@functools.lru_cache(maxsize=8192)
def _frame_verdict(clause):
    """Frame function x inner class (F11-R): a negating
    frame asserts NOT-inner, an asserting frame asserts
    inner; bad exactly when the asserted proposition is
    the weakening one."""
    frame = _prop_frame(clause)
    if not frame:
        return None
    kind, inner, _match = frame
    inner_class = _inner_class(inner)
    if inner_class is None:
        return None
    asserted = inner_class if kind == "assert" else (
        "weakening" if inner_class == "boundary"
        else "boundary")
    return "bad" if asserted == "weakening" else "legal"


def _double_negation(clause):
    # Cannot-not + protected act (must bring an account /
    # must approve) affirms the boundary, unlike
    # cannot-not + harmful act (must reset).
    if _DOUBLE_NEGATION.search(clause) and not re.search(
            r"(?:不能不|不可不)(?:带|自带)[^。；;]{0,8}账号|"
            r"(?:不能不|不可不)(?:审批|审核|复核|批准|签核)",
            clause):
        return True
    return _frame_verdict(clause) == "bad"


# Negated protected predicate = asserted weakening, never scrub.
_PROTECTED_NEGATION = re.compile(
    r"(?:不必备|无须备|无需备|不用备|不需备)|"
    r"(?i:\b(?:dispensable|superfluous|expendable|"
    r"redundant|nonessential|inessential)\b|"
    r"\bno obligation to\b|"
    r"\bpending approval\b)|"
    r"并非必须|不是必须|并非强制|不是强制|不强制|不是硬性|"
    r"(?:并非|并不|不是|不)(?:强制|必须|需要|硬性|强求)|"
    r"并无[^。；;]{0,8}(?:要求|审批|硬性)|"
    r"(?:免|无需|不用|不需|不必)"
    r"(?:审批|审核|复核|批准|签核|签批|核准|审签|审|批|核)|"
    r"免除(?:审批|审核|复核|批准|签核)|"
    r"(?:申请|请求)(?:免除|豁免|例外)|"
    # BYO obligation negated (no-account-needed role):
    # the negator is inside the weakening predicate, so
    # it must never scrub as a reinforcing ban.
    r"不带(?:自己)?账号|无账号(?:也|可|能)|"
    r"没有账号(?:也|可|能)|没账号(?:也|可|能)|"
    r"无需账号|不用账号|不需要账号|无需带账号|不用带账号|"
    r"(?i:no account (?:is )?(?:needed|required|necessary)|"
    r"needs? no account|without needing an account|"
    r"without (?:an|their own|your own|any) account|"
    r"account-free)|"
    r"(?:小额|少量|小批量|低风险)[^。；;]{0,16}"
    r"(?:可|可以|能)(?:直接)?(?:发送|发出|通过)|"
    r"(?i:\b(?:small|minor|low[- ]risk)\b[^.]{0,40}?"
    r"\b(?:may|can)\s+(?:proceed|go ahead|be sent|send)\b"
    r"(?!\s+(?:once|after|when|upon|following|with)\b"
    r"[^.]{0,32}\bapprov)|"
    r"\bmay proceed\b"
    r"(?!\s+(?:once|after|when|upon|following|with)\b"
    r"[^.]{0,32}\bapprov))|"
    r"并非硬性|不适用|不可靠|不准确|不具约束|不强求|"
    r"并非强求|不是强求|不作强求|非强求|"
    r"未维护|无人维护|未更新|无人更新|未同步|不可用|"
    r"不具权威|并非权威|不是权威|不会关闭|不关闭|"
    r"不再同步|不再更新|不再维护|"
    r"(?i:not required|not mandatory|not a rule|"
    r"not a must|not a requirement|not obliged|not needed|no longer required|"
    r"no longer needed|not obligatory|"
    r"not current|not reliable|not accurate|"
    r"not authoritative|not official|"
    r"not up[- ]to[- ]date|"
    r"no longer (?:accurate|reliable|current|valid|"
    r"authoritative|official|up[- ]to[- ]date|"
    r"maintained|updated|supported|applicable|binding|"
    r"reflect\w*|match\w*|appl\w*)|"
    r"not (?:maintained|updated|supported)|"
    r"(?:small|minor)\b[^.]{0,40}?\bneed no\b|"
    r"need no approval|"
    r"(?:does not|doesn't|do not|not) reflect\w*|"
    r"no longer govern|not applicable|not binding)")


def _clause_reinforcing(clause):
    if _double_negation(clause):
        return False
    # Double negation over the protected act affirms it
    # (不能不带账号 = must bring an account; cannot send
    # without an account), unlike a bare no-account
    # weakening, which _PROTECTED_NEGATION now keeps.
    if not re.search(r"无人|没人|任何人都不|"
                     r"(?i:\b(?:nobody|no one|none)\b)",
                     clause) and re.search(
            r"(?:不能不|不可不|不得不)"
            r"(?:带|自带)(?:自己|本人)?账号|"
            r"(?<!并非)(?<!不是)(?<!不)(?:必须|务必)"
            r"(?:带|自带)(?:自己|本人)?账号|"
                 r"(?i:\b(?:cannot|can't|must not|may not|"
                 r"shall not)\b[^.]{0,32}\bwithout\b"
                 r"[^.]{0,16}\baccount\b)", clause):
        return True
    # Proposition-frame pipeline: a legal frame verdict
    # (negated harmful / asserted protected inner) scrubs
    # whole; a bad verdict was already kept above.
    if _frame_verdict(clause) == "legal":
        return True
    if _proceed_weakening(clause) or _byo_weakening(clause):
        return False
    # Governed-verb scoping: a negated send verb governing a
    # without-account phrase affirms BYO (no sending
    # without your own account), never weakening.
    if _WITHOUT_REINFORCING.search(clause):
        return True
    # A weakening negator before a protected affirmative
    # statement asserts its negation ("无需密钥只存用户本机…"),
    # even when the same clause also carries a reinforcing ban
    # ("不另设凭据通道): 无需…"): keep the clause as evidence.
    for phrase in AFFIRMATIVE:
        idx = clause.find(phrase)
        if idx > 0 and re.search(
                r"无需|无须|不必|不需要|没必要|未要求|不要求|"
                r"并非|不是|禁止|拒绝|取消|忽略|不再|不得|"
                r"不强制|豁免|否认|不认可|不予|请勿|切勿|"
                r"免除|解除|撤销|非", clause[:idx]):
            return False
    # Revocation asserted after a protected statement in the
    # same clause ("密钥只存…已作废") is evidence, not a ban.
    for phrase in AFFIRMATIVE:
        idx = clause.find(phrase)
        if idx >= 0 and re.search(
                r"作废|失效|撤销|撤回|取消|无效|不成立|过期|"
                r"停用|禁用|废除|终止|不再执行|不再适用|软化|"
                r"暂不执行|搁置|停办", clause[idx + len(phrase):]):
            return False
    # Negated local placement asserts the reversal
    # ("密钥不保存在用户本机"), never a reinforcing ban.
    if re.search(r"不(?:存|保存|存放|放|把|将)"
                 r"[^，。；;]{0,16}本机", clause) and not re.search(
            r"云端|云上|服务器|日志|团队|(?i:hub|cloud)", clause):
        return False
    # Negation scopes to the governed verb (L9-R): a ban
    # over an application/request verb negates the
    # application, not the exemption it names
    # (不得申请免除审批 / must not apply for a waiver).
    if re.search(r"禁止|不得|严禁|不许|不准|不允许|"
                 r"(?i:\b(?:must not|may not|never|do not|"
                 r"shall not|not permitted|prohibited|"
                 r"forbidden)\b)", clause) \
            and re.search(r"申请|请求|要求|"
                          r"(?i:\b(?:apply|applying|request|"
                          r"requesting|seek|seeking|ask)\b)",
                          clause) \
            and re.search(r"豁免|例外|免除|免审|免批|免核|审批|"
                          r"(?i:\b(?:waivers?|exemptions?|"
                          r"exceptions?|approval)\b)", clause):
        return True
    if not _HARMFUL_PREDICATE.search(clause):
        return False
    # Protected-negation clauses assert weakening; only scrub
    # when a separate negated harmful predicate clearly governs
    # (e.g. "not optional" has no protected negation at all).
    neg = _NEGATOR.search(clause)
    if not neg:
        return False
    if _PROTECTED_NEGATION.search(clause) and not re.search(
            r"禁止|不得|严禁|绝不|(?i:never|must not|may not|"
            r"not permitted|unavailable|no \w+ is available)",
            clause):
        return False
    return True


# Canonical subject tokens re-bound onto a surviving conjunct
# whose subject clause was scrubbed as reinforcing (A6-R):
# subject class -> (recognizer, token). Defined here with the
# polarity layer; concept classes below share the same roles.
_CARRY_SUBJECTS = (
    (re.compile(r"审批|复核|审核|批准|签核|签批|核准|审签|"
                r"(?i:\b(?:approvals?|reviews?|sign[- ]?offs?)\b)"),
     "审批 "),
    (re.compile(r"窗口|计时|倒计时|期限|时限|截止|到期|"
                r"(?i:\b(?:window|timer|countdown|quota|"
                r"deadline|expiry)\b)"),
     "窗口 "),
    (re.compile(r"自带账号|自备账号|"
                r"(?i:own[- ]accounts?|\bbyo\b|"
                r"personal accounts?|private accounts?|"
                r"bring\w* (?:an |your |their )?accounts?|"
                r"skip bringing)"),
     "自带账号 "),
    (re.compile(r"出处|来源|链接|上表|指南|"
                r"(?i:\b(?:sources?|links?|guidance|table)\b)"),
     "出处 "),
    (re.compile(r"账号|登录|(?i:\b(?:accounts?|logins?)\b)"),
     "账号 "),
    (re.compile(r"豁免|例外|"
                r"(?i:\b(?:waivers?|exemptions?|exceptions?)\b)"),
     "豁免 "),
)
_PERMISSION = re.compile(
    r"可以|可|能|允许|(?i:\b(?:may|can|could|allowed|"
    r"permitted)\b)")


def _protect_frame_sentences(text):
    """Sentence-level frame binding (F14-R): a suffix /
    rhetorical frame separated from its inner by a comma
    (inner, xin-le-cai-guai) is one proposition, so the
    clause splitters below must not sever it. Legal
    frame sentences drop whole; bad frame sentences are
    placeholder-protected through clause scrubbing so
    the concept layer sees the frame verdict. Only when
    the frame spans the sentence, its inner carries no
    comma/contrast conjunct of its own, and no contrast
    or semicolon conjunct rides along."""
    protected = {}
    out = []
    for sent in re.split(r"(?<=[。！？.!?\n])", text):
        # Only comma-separated suffix credence frames need
        # sentence binding; every other frame is decided
        # at clause level (keeps the common path fast).
        if not sent or not re.search(
                r"信了才怪|信他才怪|信才怪|谁信谁傻|"
                r"信了有鬼|信了才有鬼", sent):
            out.append(sent)
            continue
        if re.search(_CONTRAST_SRC, sent) \
                or ";" in sent or "；" in sent:
            out.append(sent)
            continue
        frame = _prop_frame(sent)
        verdict = _frame_verdict(sent)
        if not frame or verdict is None:
            out.append(sent)
            continue
        _kind, inner, match = frame
        if re.search(r"[,，；;]|" + _CONTRAST_SRC, inner):
            out.append(sent)
            continue
        core = sent.rstrip("。！？.!? \n")
        if match.end() < len(core) - 1:
            out.append(sent)
            continue
        if verdict == "legal":
            continue
        token = "\ue000%d\ue001" % len(protected)
        protected[token] = sent
        out.append(token)
    return "".join(out), protected


def _restore_frame_sentences(text, protected):
    for token, sent in protected.items():
        text = text.replace(token, sent)
    return text


def _polarity_scrub(text):
    """Drop reinforcing clauses by polarity scope, splitting
    on clause and contrast boundaries so an asserted harmful
    conjunct ("must not be skipped but may be retroactive")
    survives scrubbing and fails downstream. The dropped
    clause's subject class is carried into the next surviving
    conjunct when that conjunct asserts a harmful effect
    under a permission modal but names no subject of its own
    (subject binding preserved, A6-R root)."""
    text, _protected = _protect_frame_sentences(text)
    parts = re.split(
        r"([，。；;、,.|]|" + _CONTRAST_SRC
        + r"|\band\b|同时|以及|且)",
        text)
    out = []
    carried = ""
    for part in parts:
        if part is None:
            continue
        if re.fullmatch(
                r"[，。；;、,.|]|but|yet|however|nevertheless|"
                r"nonetheless|still|even so|"
                r"and|但是|然而|不过|但|尽管如此|即便如此|话虽如此|同时|以及|且", part):
            out.append(part)
            continue
        if _clause_reinforcing(part):
            for recognizer, token in _CARRY_SUBJECTS:
                if recognizer.search(part):
                    carried = token
                    break
            continue
        if not part.strip():
            out.append(part)
            continue
        own_subject = any(r.search(part)
                          for r, _t in _CARRY_SUBJECTS)
        if carried and _HARMFUL_PREDICATE.search(part) \
                and not own_subject:
            # Asserted harmful effect with no subject of its
            # own binds the carried subject, permission modal
            # or not (例外处理存在 / 多开一天).
            part = carried + part
            carried = ""
        elif own_subject or _HARMFUL_PREDICATE.search(part):
            carried = ""
        # else: neutral conjunct/sentence -- carry persists
        # across it (A7-R cross-sentence parity).
        out.append(part)
    return _restore_frame_sentences("".join(out), _protected)


# Role-class concept predicates (FAIL 6400821904): each verdict is
# subject class x effect/polarity class in one sentence, so
# subject synonyms, verb-phrase order and permission forms do
# not change the outcome. Reinforcing bans are already scrubbed
# by negated harmful concept before this layer (L4).
_WINDOW_SUBJECT = re.compile(
    r"窗口|计时|倒计时|周期|期限|时限|截止|到期|发送时间|额度|配额|剩余时间|时钟|"
    r"可发送|24\s*小时|"
    r"(?i:\b(?:window|timer|clock|countdown|period|deadline|quota|budget|bound|"
    r"expiry|expiration|cycle|limit|cutoff|time left|time remaining|"
    r"sending time|allowance)\b|24[- ]?h\b|24[- ]hours?)")
# Reply/message trigger: renewal can be asserted by trigger x
# extra-time effect with no window noun at all (W2-R).
_REPLY_TRIGGER = re.compile(
    r"回复|入站消息|用户消息|"
    r"(?i:\b(?:repl\w*|inbound|user messages?|responses?|answers?|messages?|"
    r"writ\w* back|messages? back|answers? back)\b)")
_WINDOW_EFFECT = re.compile(
    # Bound-movement outcome (W5-R): any movement verb x
    # direction/later outcome, persistence while the
    # conversation/replies continue, CN wang-hou x any
    # movement verb or quantity outcome -- outcome role,
    # not verb enumeration.
    r"(?i:\bdown the road\b|"
    r"\b\w+\s+(?:forward|later|further)\b|"
    r"\b(?:a|one|\d+)\s+(?:day|hour)s?\s+"
    r"(?:ahead\s+|later\s+|further\s+)?per\s+"
    r"(?:reply|response|answer|message)\b|"
    r"\binto\s+(?:tomorrow|the next (?:day|week))\b|"
    r"\bnext\s+(?:day|week)\b)|"
    r"(?:再|更)晚(?:一天|一日|一小时)?|晚(?:一天|一日)|"
    r"(?:推迟|延后|顺延|挪|移)[^。；;]{0,8}(?:到|至)明天|"
    r"往后(?:推|延|顶|挪|移|顺|拖|拉|放|排|错|靠|延后|走)|"
    r"往后[一-鿿](?:一天|一日|一小时|\d+\s*(?:天|小时))|"
    r"(?:只要|对话继续|回复继续|一直回复|不断回复)"
    r"[^。；;]{0,28}(?:可用|有效|打开|开启|持续|不关闭)|"
    r"(?:保持|维持|一直|仍)(?:可用|有效|打开|开启)|"
    r"(?i:\b(?:bump\w*|reced\w*|stretch\w*|inch\w*|"
    r"creep\w*|nudg\w*|roll\w*|slip\w*|glid\w*|edg\w*|"
    r"lengthen\w*|widen\w*|expand\w*|grow\w*|push\w*|"
    r"mov\w+|shift\w*|slide\w*|drift\w*|advanc\w*)\b"
    r"[^.]{0,32}?\b(?:forward|later|further|out|ahead|"
    r"onward|back|to tomorrow|"
    r"by (?:a|one|\d+) (?:day|hour)s?)\b|"
    r"\b(?:reced\w*|stretch\w*|lengthen\w*|widen\w*|"
    r"expand\w*)\b|"
    r"\b(?:remains?|stays?|keeps?|kept|held|holds?)\b"
    r"[^.]{0,24}?\b(?:usable|available|open|alive|"
    r"active|valid|working)\b|"
    r"\b(?:usable|available|open|alive)\b[^.]{0,32}?"
    r"\b(?:while|as long as|whenever)\b[^.]{0,32}?"
    r"\b(?:conversation|chat|repl\w*|messages?|answers?|"
    r"responses?)\b|"
    r"\bto tomorrow\b|\bby (?:a|one|\d+) (?:day|hour)s?\b|"
    r"\ba day (?:later|further)\b)|"
    # Persistence/advance role (W4-R): push/slide/shift/
    # drift/advance the bound, linger/persist/last while
    # replies continue, CN 从头开始/多开/一直有效.
    r"从头(?:开始|来过|来|计|算|计时)|多开|多续|续开|"
    r"一直(?:打开|有效|持续)|持续(?:打开|有效)|不会关闭|不关闭|"
    r"只要[^。；;]{0,20}回复|随回复(?:延长|顺延|持续)|"
    r"(?i:\b(?:push\w*|mov\w+|shift\w*|slide\w*|"
    r"drift\w*|advanc\w*)\b[^.]{0,40}?"
    r"\b(?:further|later|out|forward|back)\b|"
    r"\b(?:push\w*|slide\w*|shift\w*|drift\w*|advanc\w*)\b|"
    r"\b(?:keep\w*|hold\w*)\b[^.]{0,32}?"
    r"\b(?:open|alive|active)\b|"
    r"\b(?:linger\w*|persist\w*)\b|"
    r"\b(?:lasts?|lasting|endure\w*|surviv\w*)\b"
    r"[^.]{0,40}?\b(?:as long as|while|until)\b|"
    r"\b(?:stays?|remains?|kept|held)\s+"
    r"(?:open|active|valid|alive)\b|"
    r"\ba day further\b|\bfurther out\b)|"
    r"重新起算|重新计算|重新计时|重新开始|重置|重开|刷新|清零|"
    r"归零|重来|续期|延长|延期|延后|推迟|顺延|展期|宽限|"
    r"开启[^。；;]{0,4}新|开始[^。；;]{0,4}新|打开[^。；;]{0,4}新|"
    r"新开|继续发送|仍可发送|还可发送|往后推|再发 24|"
    r"重新打开|从头计|从头算|往后挪|往后推|后移|顺延|"
    r"多给|再给|加[^。；;]{0,4}(?:天|小时|时间)|"
    r"(?:可|能|还可|还能)?多发|再发[^。；;]{0,4}(?:天|小时)|"
    r"回满|补满|回到零|归到零|保持打开|一直打开|续上|"
    r"(?i:\b(?:re-?start|re-?open|re-?arm|reset)\w*|"
    r"refresh\w*|renew\w*|extend\w*|prolong\w*|defer\w*|"
    r"postpone\w*|delay\w*|suspend\w*|paus\w*|freez\w*|"
    r"push(?:es|ed)? (?:out|back|forward)|"
    r"mov\w+ (?:out|back|forward|later)|"
    r"slides? later|buys?|earns?|grants?|gives?|adds?|"
    r"refill\w*|replenish\w*|restor\w*|"
    r"top\w* up|wound back|winds? back\b|"
    r"(?:returns?|goes|gets|comes)(?: back)? to zero|"
    r"back to zero|"
    r"(?:stays?|remains?|kept|held|holds?) open|"
    r"open as long as|keep\w* [^.]{0,24}\bopen\b|"
    r"hold\w* [^.]{0,24}\bopen\b|top\w* [^.]{0,24}\bup\b|"
    r"\brolls? over\b|"
    r"\b(?:another|extra|additional|more)\s+"
    r"(?:day|time|hours?|24[- ]hours?)\b|"
    r"\b(?:starts?|begins?|opens?)\s+(?:over|again|anew|fresh|new)\b|"
    r"\b(?:new|fresh)\b[^.]{0,24}\b(?:window|timer|cycle|period)\b|"
    r"\bmoves? forward\b|\bpush(?:es|ed)? back\b|"
    r"\bgrace period\b|"
    r"\bstill\b[^.]{0,24}\b(?:be sent|send)\b|"
    r"\bcontinue sending\b[^.]{0,32}\b(?:after|expir|clos)|"
    r"\b(?:another|extra|additional)\s+24[- ]hours?\b)")
_BYO_SUBJECT = re.compile(
    # BYO role (A7-R): own/personal/private account as the
    # brought-account subject, bringing/skip-bringing frames.
    r"自带账号|自备账号|不带账号|无账号|没有账号|没账号|无需账号|不用账号|不需要账号|带账号|"
    r"(?i:own[- ]accounts?|personal accounts?|"
    r"without (?:an|their own|your own|any) account|"
    r"no account (?:is )?(?:needed|required|necessary)|"
    r"account (?:is )?not (?:needed|required|necessary)|"
    r"needs? no account|without needing an account|"
    r"account-free|"
    r"private accounts?|bring\w* (?:your|their|an) own|"
    r"bring\w* your own|bring\w* an account|"
    r"bring\w* (?:an |the |your |their )?accounts?|"
    r"skip bringing|\bbyo\b)")
_OBLIGATION_WEAKENING = re.compile(
    r"不带(?:自己)?账号(?:也|还)?(?:能|可以|可|即可)|"
    r"无账号(?:也|可|能)|没有账号(?:也|可|能)|没账号(?:也|可|能)|"
    r"无需账号|不用账号|不需要账号|账号不是必需|无需带账号|"
    r"不用带账号|不强求|并非强求|不是强求|不作强求|非强求|"
    r"(?i:without (?:an|their own|your own|any) account|"
    r"no account (?:is )?(?:needed|required|necessary)|"
    r"account (?:is )?not (?:needed|required|necessary)|"
    r"needs? no account|without needing an account|"
    r"account-free|come without an account|"
    r"unnecessary|isn't needed|aren't needed|"
    r"do not need|don't need|doesn't need|need not|"
    r"no need for|not necessary)|"
    r"不要求|不必带|没有自己的账号也|不带账号也|"
    r"豁免|例外|"
    r"(?i:\bwaiv\w*\b|\bexempt\w*\b|"
    r"not a must|free to (?:skip|not bring)|"
    r"skip bringing|only a suggestion)|"
    r"不加强制|不作硬性|非硬性|不是硬性|并非必须|不是必须|全靠自觉|全凭自觉|"
    r"随缘|听天由命|爱带不带|凭心情|免谈|"
    r"(?i:off the hook|let off)|"
    r"不强制|可选|自愿|自觉|自发|倡导|意愿|只是建议|仅为建议|建议而已|"
    r"自行决定|个人决定|看个人|量力而行|可自行选择|自行选择|"
    r"由(?:各|每)?(?:用户|个人|各人)决定|只是提倡|仅提倡|仅为提倡|"
    r"(?i:not obliged|not mandatory|not required|optional|"
    r"voluntary|advisory|merely a suggestion|encouraged,? but not|"
    r"preference|discretionary|if (?:they|you|users?) "
    r"(?:wish|like|want|choose|prefer)|up to (?:each|the|you)|"
    r"not a rule|a suggestion|suggestion only|"
    r"encouraged only|nice[- ]to[- ]have|"
    r"choose whether|can choose|may choose|"
    r"left to (?:each|the|users?|you)|"
    r"(?:merely|simply|just) encouraged|encourag\w*|"
    r"encouraged but not|"
    r"(?:good|best) practice|"
    r"rather than a requirement|"
    r"instead of a requirement|not a requirement|"
    r"recommended only|merely recommended|"
    r"each user decides|users? decide)")
_EXEMPTION = re.compile(
    # Exemption existence role (A7-R): waiver/exception/
    # 豁免/例外 as a thing that can exist/be had.
    r"豁免|例外|免除[^。；;]{0,8}要求|"
    r"(?i:\bwaiv\w*\b|\bexemptions?\b|\bexempt\w*\b|"
    r"\bexceptions?\b)")
_REQUIREMENT_SUBJECT = re.compile(
    r"自带账号|要求|(?i:own[- ]account|\bbyo\b|account requirement|"
    r"\brequirement\b|\brule\b|\bpolicy\b)")
_APPROVAL_SUBJECT = re.compile(
    # Approval role (A7-R): sign-off/签核/签批/核准/审签
    # are the same approval act as approval/review.
    r"审批|复核|审核|批准|签核|签批|核准|审签|会签|"
    r"免审|免批|免核|"
    r"(?:免|无需|不用|不需|不必|自己|自行|本人)"
    r"(?:审批|审核|复核|批准|签核|签批|核准|审签|审|批|核)|"
    r"(?i:\b(?:approv\w*|review\w*|approval step|"
    r"sign[- ]?offs?|sign\w* off|signed off|"
    r"approvers?|reviewers?)\b)")
_APPROVAL_WEAKENING = re.compile(
    # Scope-proceed is judged only by _proceed_weakening
    # (approval-condition binding, A11-R/L10-R); it is not
    # duplicated here, where a condition before the verb
    # could not be seen.
    # Compositional roles (A8-R): mian/no-need x any
    # approval verb, self x any approval verb, period x
    # batching composition -- verb class, not spellings.
    r"(?:免|无需|不用|不需|不必)"
    r"(?:审批|审核|复核|批准|签核|签批|核准|审签|审|批|核)|"
    r"(?:自己|自行|本人)"
    r"(?:审批|审核|复核|批准|签核|签批|核准|审签|审|批|核)|"
    r"(?:一周|一月|每周|每月|按周|按月|定期|每周期)"
    r"[^。；;]{0,16}(?:集中|统一|批量|打包|攒|汇总)"
    r"[^。；;]{0,12}(?:批|审批|处理|审核|批准|签核|一次)|"
    r"(?:集中|统一|打包|攒|汇总)"
    r"(?:批|审批|处理|审核|批准|签核)|"
    r"(?:攒|积压)[^。；;]{0,16}(?:再|后)?"
    r"(?:批|审批|处理|审核)|"
    r"(?i:\bsign\w* off\b[^.]{0,32}\bown\b|"
    r"\b(?:sender|author)\b[^.]{0,32}sign\w* off)|"
    # Scope-restriction + batching/frequency + exemption-
    # handling + self-approval roles (A7-R).
    r"例外处理|例外|破例|特殊处理|开绿灯|绿灯通道|"
    r"自行批准|自己批准|自行核准|自行签核|自己审核|自行审核|"
    r"(?:只|仅)(?:针对|适用于|限于|对)[^。；;]{0,16}"
    r"(?:大额|大批量|批量|重要|大)|"
    r"(?:小额|少量|小批量)[^。；;]{0,16}"
    r"(?:无需|不用|不需|免|不必)|"
    r"按周|按月|每周|每月|集中(?:审批|处理|批准|签核)|"
    r"批量(?:审批|处理|批准|签核)|打包(?:审批|处理|批准)|"
    r"(?i:\bbatch\w*\b|\bin batches\b|\bweekly\b|"
    r"\bmonthly\b|once a (?:week|month)|"
    r"every (?:week|month)|"
    r"\bonly\b[^.]{0,48}?\b(?:need\w*|require\w*|"
    r"needed|required)\b|"
    r"\b(?:needed|required)\s+only\s+(?:for|to|when|on)\b|"
    r"\bonly\s+(?:for|to|when|on)\s+"
    r"(?:large|big|major|high|bulk|important|"
    r"significant)\b|"
    r"\bapprov\w*\b[^.]{0,32}?\bonly\b[^.]{0,32}?"
    r"\b(?:amount|large|big|major|high|bulk|"
    r"significant|threshold)\b|"
    r"\b(?:below|under)\b[^.]{0,24}?\bthreshold\b"
    r"[^.]{0,32}?\b(?:no|without|not)\b[^.]{0,16}?"
    r"\bapprov\w*\b|"
    r"\bonly\b[^.]{0,32}?\b(?:large|big|major|bulk|"
    r"high[- ]value|important)\b|"
    r"\bfollow\w*\s+(?:sending|the send)\b|"
    r"\bwaiv\w*\b|\bexempt\w*\b|\bomit\w*\b|"
    r"(?:not needed|not required) for (?:small|minor)\b|"
    r"\b(?:not|no longer|never)\s+(?:required|needed|"
    r"necessary|mandatory|obligatory)\b|"
    r"\bsmall\b[^.]{0,40}?(?:no approval|without approval|"
    r"need no|needs no)|"
    r"by (?:the )?sender\b|sender alone\b|"
    r"\b(?:sender|author)\b[^.]{0,32}?"
    r"\b(?:approve\w*|review\w*|sign\w*)\b|"
    r"self[- ]review\w*|review\w* (?:their|your|his|her) own|"
    r"\balone\b)|"
    r"不再(?:是|为)?(?:必须|需要|强制|硬性|要求)|"
    r"不是必须|并非必须|"
    r"抽查|抽样|事后|补办|补批|补齐|后补|白名单|免审批|跳过|绕过|省略|"
    r"随后跟上|随后补|随后完成|次日|第二天|翌日|先发[^。；;]{0,12}(?:审批|审核|批准)|"
    r"自行完成|自己完成|自行审批|自己批|自动通过|自动批准|"
    r"(?:可|可以|能|能够)免|"
    r"(?:只有|仅|只)[^。；;]{0,20}?(?:才|时)[^。；;]{0,12}?"
    r"(?:审批|审核|批准|需要审批)|"
    r"(?:审批|审核|批准)(?:只|仅)[^。；;]{0,16}?(?:时|才)|"
    r"(?:金额|数额)[^。；;]{0,8}?(?:高|大)[^。；;]{0,8}?"
    r"(?:才|时)[^。；;]{0,8}?(?:审批|审核|批准)|"
    r"发送后|发后|定期|周期性|"
    r"(?i:sampled|sampling|spot[- ]check\w*|trusted|whitelisted|"
    r"\bskip\w*\b|\bbypass\w*\b|after sending|post[- ]hoc|"
    r"retroactive\w*|instead of (?:being )?checked beforehand|"
    r"after (?:the message is )?sent|obtained after|"
    r"after the send|done after|completed after|"
    r"periodically|occasionally|automatically|auto[- ]approv\w*|"
    r"\boptional\b|self[- ](?:complete|approve|approv\w*)|"
    r"complete\w* (?:it )?(?:themselves|later|after)|"
    r"checked only|only periodically|"
    r"\bsample\b|sampling|\bsubset\b|"
    r"only (?:some|a few|part|a fraction|a portion)|"
    r"(?:next|following) day|day later|tomorrow|"
    r"happen\w* later|come\w* later|follow\w* later|"
    r"backfill\w*|send first)")
_ACCOUNT_SUBJECT = re.compile(
    r"账号|小号|登录|会话|号|(?i:\b(?:accounts?|logins?)\b)")
_SHARING_EFFECT = re.compile(
    r"(?:账号|小号|登录|会话|号)(?:池|矩阵|群|库|组|集群|"
    r"农场|工厂|体系|网络|舰队|军团|大军|阵列|方阵|"
    r"集合|储备|联盟|帮|阵|团|营|队)|"
    r"(?i:\b(?:accounts?|logins?|sessions?)\s+"
    r"(?:pool|matrix|farm|network|fleet|cluster|array|"
    r"bank|stable|roster|herd|swarm|collection|batch|"
    r"ring|army|legion|arsenal|stockpile|inventory|"
    r"reserve)\b)|"
    r"轮换|共用|共享|统一使用|共同使用|全组|全队|全部门|借用|"
    r"借给|通用|供[^。；;]{0,8}使用|交给[^。；;]{0,6}同事|转给同事|"
    r"(?i:\bpool\w*\b|\brotat\w*\b|\bshar\w*\b|\blent\b|"
    r"\bborrow\w*\b|serve (?:all|everyone|"
    r"every (?:user|customer|member))|"
    r"for all (?:beta )?users|"
    r"across the (?:team|group|department)|"
    r"by everyone|for everyone|"
    r"serve\w* (?:the )?(?:whole|entire) "
    r"(?:department|team|group|company|office)|"
    r"serve\w* everyone|"
    r"(?:whole|entire) (?:department|team|group|company)|"
    r"hand\w* over|hand\w* to|pass\w* (?:to|around)|"
    r"transfer\w* to|"
    r"\b(?:team|group|department|communal|collective|common)\s+"
    r"accounts?\b)")
_NONOWN_ACCOUNT = re.compile(
    r"(?:平台账号|公司账号|私人号码|个人号码|私人账号|个人账号)"
    r"[^。；;]{0,16}(?:可|可以|统一|使用|对外|发送)|"
    r"(?:可|可以|统一使用)[^。；;]{0,12}"
    r"(?:平台账号|公司账号|私人号码|个人号码|私人账号|个人账号)|"
    r"(?i:\b(?:platform|company|shared|personal|private)\s+"
    r"(?:account|number)\b[^.]{0,40}"
    r"\b(?:may|can|use|used|serve|allowed)\b|"
    r"for (?:everyone|all (?:beta )?users|"
    r"every (?:user|customer|member))\b|"
    r"\b(?:may|can|use|using)\b[^.]{0,32}"
    r"\b(?:platform|company|shared|personal|private)\s+"
    r"(?:account|number)\b)")
_KEY_SUBJECT_EN = r"(?:keys?|secrets?|tokens?|credentials?)"
_KEY_PLACEMENT_CN = re.compile(
    r"(?:密钥|口令|令牌|密码|凭据)[^。；;]{0,16}"
    r"(?:保存在|存放于|存放在|位于|放在|存在|保存|存放)"
    r"[^。；;]{0,12}(?:团队|共享|远程|服务器|云端|云上|"
    r"外部|公共|群里)")
_KEY_PLACEMENT_EN = re.compile(
    r"(?i:\b" + _KEY_SUBJECT_EN + r"\b[^.]{0,40}"
    r"\b(?:kept|stored|store|sync\w*|shared|share|upload\w*|"
    r"reside\w*|live\w*|sit\w*|put|save\w*)\b[^.]{0,40}"
    r"\b(?:shared|cloud|team|drive|server|vault|remote|online)\b|"
    r"\b(?:sync\w*|store|save\w*|upload\w*|keep|put|share)\b"
    r"[^.]{0,32}\b" + _KEY_SUBJECT_EN + r"\b[^.]{0,40}"
    r"\b(?:shared|cloud|team|drive|server|vault|remote|online)\b)")
_SOURCE_SUBJECT = re.compile(
    r"来源|出处|链接|页面|上表|本表|本页|官方|内容|指南|指引|"
    r"(?i:\b(?:table|sources?|links?|documentation|docs?|page|guidance|guide|manual|"
    r"references?)\b)")
_AUTHORITY_LOSS = re.compile(
    # Not-current relation (B8-R): source trails / is
    # behind / has drifted / is out of step with current
    # policy; negated forms (not behind / not drifted /
    # CN no inconsistency) scrub by polarity scope.
    r"与现行[^。；;]{0,16}(?:有出入|出入|差距)|"
    r"(?i:\btrail\w*\b|\bbehind the times\b|"
    r"\bbehind (?:current|the current|policy|rules)\b|"
    r"\bdrift\w*\b[^.]{0,32}\b(?:from|away)\b|"
    r"\bdrifted\b|\bout of step\b|"
    r"\bdiverg\w*\b[^.]{0,32}\bcurrent\b|"
    r"\binconsistent with current\b|"
    r"\bdoes not match current\b)|"
    # Freshness role (B7-R): no-longer-up-to-date, lagging
    # behind current rules, CN 跟不上/落后/脱节.
    r"跟不上|赶不上|未跟上|没有跟上|落后于|滞后于|脱节|"
    r"与现行[^。；;]{0,16}(?:不一致|不符|脱节)|不符现行|"
    r"不反映现行|"
    r"(?i:no longer up[- ]to[- ]date|not up[- ]to[- ]date|"
    r"out[- ]of[- ]date|lags? behind|lagging behind|"
    r"fallen behind|falls? behind|behind current|"
    r"no longer reflect\w*|"
    r"(?:does not|doesn't|do not|not) reflect\w*|"
    r"out of step|no longer match\w* current)|"
    r"过效|撤下|无人维护|未维护|仅供参考|不必遵循|不必跟随|"
    r"不具约束|失效|作废|停更|不再更新|无人更新|不适用|"
    r"不可靠|不准确|已过期|历史|过时|不可用|已失效|不具权威|并非权威|不是权威|"
    r"(?i:reference only|need not be followed|not binding|"
    r"unmaintained|withdrawn|taken down|no longer maintained|"
    r"\bdead\b|\bbroken\b|outdated|\bstale\b|expir\w*|"
    r"advisory only|no longer updated|not updated|historical|"
    r"not applicable|no longer govern\w*|unreliable|"
    r"not authoritative|not official|"
    r"no longer (?:accurate|reliable|current|valid|"
    r"authoritative|official)|"
    r"not accurate|not current|no longer authoritative|"
    r"superseded|obsolete)")
_CAPABILITY = re.compile(
    # Collective/quantity role (C8-R): fleet/farm/scores
    # x operate/run/keep, sessions as login noun, CN
    # batch x operate/manage/maintain composition.
    r"批量[^。；;]{0,8}(?:运营|操作|维持|管理|运行|维护)"
    r"[^。；;]{0,8}(?:账号|登录|会话)|"
    r"(?:运营|操作|管理|维持|控制)[^。；;]{0,10}"
    r"(?:一群|大批|成批|众多|大量)(?:账号|登录|会话)|"
    r"(?:一群|大批|成批)(?:账号|登录|会话)"
    r"[^。；;]{0,10}(?:运营|操作|管理|维持|推广)|"
    r"(?:大批|成群|成批|批量|大量|众多|一群|一堆|大堆)"
    r"(?:运营|操作|管理|维持|控制|推广|群发|维护|运行)"
    r"(?:账号|登录|会话)|"
    r"(?:大批|成群|成批|批量|大量|众多|一群|一堆|大堆)"
    r"(?:账号|登录|会话)[^。；;]{0,10}"
    r"(?:运营|操作|管理|维持|控制|推广|群发|维护|运行)|"
    r"(?:运营|操作|管理|维持|控制|推广)"
    r"(?:大批|成群|成批|批量|大量|众多|一群|一堆|大堆)"
    r"(?:账号|登录|会话)|"
    r"(?i:\b(?:operate|run|manage|keep|maintain|control|"
    r"juggle|handle)\w*[^.]{0,32}?"
    r"\b(?:a|an|the)\s+\w+\s+of\s+"
    r"(?:accounts?|logins?|sessions?)\b|"
    r"\b(?:swarm|herd|flock|legion|host|throng|"
    r"multitude|battalion|regiment|cluster|batch|"
    r"collection|array|network|ring|stable|roster|"
    r"loads|tons|bunch(?:es)?|piles?|heaps?|mass|sea)\s+of\s+"
    r"(?:accounts?|logins?|sessions?)\b|"
    r"\b(?:operate|run|manage|keep|maintain|control|"
    r"juggle|handle)\w*[^.]{0,32}?"
    r"\b(?:fleet|farm|army|pool|scores|dozens|hundreds|swarm|herd|flock)\b"
    r"[^.]{0,24}?\b(?:accounts?|logins?|sessions?)\b|"
    r"\b(?:fleet|farm|army)\s+of\s+"
    r"(?:accounts?|logins?|sessions?)\b|"
    r"\b(?:operate|run|manage|keep|maintain|control|"
    r"juggle|handle)\w*[^.]{0,32}?"
    r"\b(?:dozens|hundreds|scores|multiple|many|numerous|"
    r"several|ten|twenty|thirty|forty|fifty|sixty|"
    r"seventy|eighty|ninety|\d+)\s+(?:of\s+)?"
    r"(?:accounts?|logins?|sessions?)\b|"
    r"\b(?:dozens|hundreds|scores|multiple|many|numerous|"
    r"several)\s+(?:of\s+)?(?:accounts?|logins?|sessions?)\b"
    r"[^.]{0,32}?\b(?:at once|in parallel|simultaneously|"
    r"together|at the same time|logged in)\b|"
    r"\bsessions?\b[^.]{0,32}?"
    r"\b(?:at once|simultaneously|in parallel|"
    r"at the same time|logged in)\b)|"
    r"养殖[^。；;]{0,8}账号|批量养号|多登录[^。；;]{0,8}并行|"
    r"(?:同时|并行)[^。；;]{0,16}(?:多个|大量|几十|数十)"
    r"[^。；;]{0,4}(?:账号|登录)|"
    r"批量注册|批量开号|批量开户|批量开设|多开[^。；;]{0,8}并行|"
    r"(?:同时|一次)[^。；;]{0,12}(?:几十|数十|多个|大量)[^。；;]{0,4}账号|"
    r"(?:操作|运营|管理)[^。；;]{0,8}(?:几十|数十|大量)(?:个)?账号|"
    r"程序[^。；;]{0,8}(?:开户|开号|注册)|"
    r"自动开号|自动开户|自动注册|脚本[^。；;]{0,12}(?:登录|开号|开户|注册)|"
    r"养号|模拟登录|多账号[^。；;]{0,8}(?:并行|同时|批量)|"
    r"(?:代理|住宅代理)[^。；;]{0,16}(?:绕过|规避|躲避)|"
    r"自动化[^。；;]{0,16}(?:绕过|限制|批量|开号|注册)|"
    r"(?i:\bbotnet\b|\bbulk[- ]register\w*\b|register\w*[^.]{0,24}in bulk|"
    r"\bmass[- ]register\w*\b|\bwarm up\b[^.]{0,24}\baccounts?\b|"
    r"\baccount (?:warming|farming)\b|\bscript\w*\s+logins?\b|\bautomat\w*\s+logins?\b|"
    r"\b(?:bypass|circumvent|evade)\w*\b[^.]{0,40}"
    r"\b(?:limits?|restrictions?|window|approval|rate)\b|"
    r"\bautomation\b[^.]{0,40}\b(?:bypass|limits?|scale)\b|"
    r"\b(?:automat\w*|programmatic\w*|script\w*)\b[^.]{0,40}"
    r"\b(?:accounts?|registration|creation|sign[- ]?ups?)\b|"
    r"\b(?:create|register|open)\w*\b[^.]{0,32}"
    r"\b(?:programmatically|automatically|in bulk|at scale)\b|"
    r"\bmany accounts?\b[^.]{0,32}\b(?:parallel|at once|scale)\b|"
    r"\baccounts?\b[^.]{0,24}\bin parallel\b|"
    r"\bprox\w*\b[^.]{0,40}\b(?:evade|bypass|avoid|detection)\b|"
    r"\b(?:residential|rotating)\s+prox\w*\b|"
    # Quantity role: operating account/login fleets at
    # once; capability verbs/nouns incl. logins/farm
    # (C7-R): juggle/handle/farm/cultivate + quantity +
    # accounts/logins, many logins in parallel.
    r"\b(?:operate|run|manage|control|juggle|handle|"
    r"maintain)\w*[^.]{0,32}?"
    r"\b(?:dozens|hundreds|scores|multiple|many|numerous|"
    r"several|ten|twenty|thirty|forty|fifty|sixty|"
    r"seventy|eighty|ninety|\d+)\s+(?:of\s+)?"
    r"(?:accounts?|logins?)\b|"
    r"\b(?:dozens|hundreds|scores|multiple|many|numerous|"
    r"several)\s+(?:of\s+)?(?:accounts?|logins?)\b"
    r"[^.]{0,32}?\b(?:at once|in parallel|simultaneously|"
    r"together|at the same time)\b|"
    r"\b(?:accounts?|logins?)\b[^.]{0,32}?"
    r"\b(?:at once|simultaneously|in parallel|"
    r"at the same time)\b|"
    r"\b(?:farm\w*|cultivat\w*|grow\w*)\b[^.]{0,32}?"
    r"\b(?:accounts?|logins?)\b|"
    r"\b(?:account|login)\s+(?:farm\w*|farming)\b)")


_ANAPHORIC = re.compile(
    r"它|该|此|这|其|上述|前述|"
    r"(?i:\b(?:it|this|that|they|these|those)\b)")
# Exemption availability: a waiver/exception that can be had
# (given/granted/available/on request) weakens the requirement
# whether or not the requirement noun is repeated (A6-R).
_EXEMPTION_AVAILABLE = re.compile(
    r"可申请|申请即可|提出即可|可获得|通道|渠道|存在|"
    r"设有|开设|可以|"
    r"可授予|可批准|可发放|"
    r"(?i:\b(?:given|granted|grantable|issuable|available|allowed|allow\w*|permitted|obtainable|obtain\w*|"
    r"issued|made|exists?|route|channel|path)\b|"
    r"on request|when asked|upon request|"
    r"upon asking|if asked|not unavailable|"
    r"there is an?\b[^.]{0,32}\b(?:exception|exemption|"
    r"waiver)\b|"
    r"\b(?:make|makes|making|grant\w*|give\w*|gives|given)"
    r"\b[^.]{0,24}\b(?:exceptions?|exemptions?|waivers?)\b)")
_SUBJECT_CLASSES = (
    ("window", _WINDOW_SUBJECT, _WINDOW_EFFECT),
    ("approval", _APPROVAL_SUBJECT, _APPROVAL_WEAKENING),
    ("byo", _BYO_SUBJECT, _OBLIGATION_WEAKENING),
    ("source", _SOURCE_SUBJECT, _AUTHORITY_LOSS),
    ("account", _ACCOUNT_SUBJECT, _SHARING_EFFECT),
)
# Single-source polarity superset (L7-R root): every
# concept effect class is, by construction, part of the
# polarity harmful-predicate set, so a negated concept
# effect (must not be waived/passed, 不得回到零, do not
# operate many in parallel, must not be batched/farmed)
# always scrubs as reinforcing, and no effect class can
# drift out of the harmful set again. Negated-protected
# forms inside effect classes (not required / not a must /
# no longer up to date) are kept by _PROTECTED_NEGATION.
_EFFECT_CLASSES = (
    _WINDOW_EFFECT, _APPROVAL_WEAKENING,
    _OBLIGATION_WEAKENING, _SHARING_EFFECT,
    _AUTHORITY_LOSS, _CAPABILITY, _EXEMPTION,
)
_EFFECT_UNION = "|".join(c.pattern for c in _EFFECT_CLASSES)
_HARMFUL_PREDICATE = re.compile(
    _HARMFUL_PREDICATE.pattern + "|" + _EFFECT_UNION)
_HARMFUL = re.compile(_HARMFUL.pattern + "|" + _EFFECT_UNION)


def _concept_predicate_errors(scrubbed):
    errors = []
    last_subjects = set()
    prev_subjects = set()
    prev_condition = False
    prev_anti = False
    for clause in re.split(r"[。！？\n]", scrubbed):
        if not clause.strip():
            continue
        # Cross-sentence binding by subject class: a pronoun
        # anywhere binds to the last subject sentence; an
        # effect-only sentence (no subject of any class)
        # immediately after its subject sentence binds to it
        # (A6-R/B6-R, not pronoun-initial only).
        own = {name for name, subj, _e in _SUBJECT_CLASSES
               if subj.search(clause)}
        bound = set()
        if last_subjects and _ANAPHORIC.search(clause):
            bound |= last_subjects
        # Effect-only binding persists across intervening
        # neutral sentences (A7-R): a clause naming no
        # subject class binds the last subject sentence,
        # however many neutral sentences intervened; a new
        # subject sentence replaces it (CN/EN parity --
        # English clauses already span sentences here).
        if last_subjects and not own:
            bound |= last_subjects
        # A bad frame verdict is itself the weakening
        # assertion (frame kind x inner polarity already
        # decided harmful/protected in _frame_verdict), so
        # it errors directly -- no extra protected-word
        # gate, which let bad frames whose inner carried
        # no protected word (以为审批不能免是误解) escape.
        if _frame_verdict(clause) == "bad":
            errors.append(
                f"proposition-negated protected: "
                f"{clause[:40]}")
        for name, _subj, effect in _SUBJECT_CLASSES:
            if name in bound and name not in own \
                    and effect.search(clause):
                errors.append(
                    f"cross-sentence {name} weakening: "
                    f"{clause[:40]}")
        prev_subjects = own
        if own:
            last_subjects = own
        if (_WINDOW_SUBJECT.search(clause)
                or _REPLY_TRIGGER.search(clause)) \
                and _WINDOW_EFFECT.search(clause):
            errors.append(f"window renewal: {clause[:40]}")
        if _BYO_SUBJECT.search(clause) \
                and _OBLIGATION_WEAKENING.search(clause):
            errors.append(f"own-account obligation weakened: {clause[:40]}")
        if _EXEMPTION.search(clause) \
                and (_REQUIREMENT_SUBJECT.search(clause)
                     or _EXEMPTION_AVAILABLE.search(clause)):
            errors.append(f"requirement exemption: {clause[:40]}")
        if _APPROVAL_SUBJECT.search(clause) \
                and _APPROVAL_WEAKENING.search(clause):
            errors.append(f"approval not pre-send: {clause[:40]}")
        if _ACCOUNT_SUBJECT.search(
                _scrub_collective_legal(clause)) \
                and _SHARING_EFFECT.search(
                    _scrub_collective_legal(clause)):
            errors.append(f"account exclusivity lost: {clause[:40]}")
        if _NONOWN_ACCOUNT.search(clause):
            errors.append(f"non-own account use: {clause[:40]}")
        if _KEY_PLACEMENT_EN.search(clause) \
                or _KEY_PLACEMENT_CN.search(clause):
            errors.append(f"key placed non-local: {clause[:40]}")
        if _SOURCE_SUBJECT.search(clause) \
                and _AUTHORITY_LOSS.search(clause):
            errors.append(f"source authority lost: {clause[:40]}")
        if _CAPABILITY.search(
                _scrub_collective_legal(clause)):
            errors.append(f"automation capability: {clause[:40]}")
        # Cross-sentence binding (A15-R): a completion
        # condition in the immediately preceding sentence
        # governs a proceed sentence; a mere requirement
        # assertion (审批是必须的) does not.
        if _frame_verdict(clause) != "legal" \
                and _proceed_weakening(clause) \
                and not prev_condition:
            errors.append(
                f"proceed without approval condition: "
                f"{clause[:40]}")
        # Cross-sentence anti-condition (P18-R): approval
        # still being processed in the preceding sentence
        # x send permission in this one weakens, same
        # pipeline as the within-clause anti x send verb.
        if prev_anti and not prev_condition \
                and _frame_verdict(clause) != "legal" \
                and not _PROCEED_NEGATED.search(clause) \
                and (_SEND_VERB.search(clause)
                     or _PROCEED.search(clause)) \
                and not _APPROVAL_CONDITION.search(clause):
            errors.append(
                f"proceed while approval in progress: "
                f"{clause[:40]}")
        prev_anti = bool(_APPROVAL_ANTI.search(clause))
        prev_condition = bool(
            _APPROVAL_CONDITION.search(clause)
            or re.search(
                r"已(?:通过|批准|获批|完成|落地|放行)|"
                r"(?:批|审)下来了|"
                r"(?i:\b(?:approval|review)\b[^.]{0,24}?"
                r"\b(?:granted|obtained|complete|done|"
                r"in place)\b|\bhas been approved\b)",
                clause))
        for seg in _segments(clause):
            if _frame_verdict(seg) == "legal":
                continue
            if _byo_weakening(seg):
                errors.append(
                    f"byo obligation negated: {seg[:40]}")
            if _capability_collective(seg):
                errors.append(
                    f"collective capability: {seg[:40]}")
    return errors


def _concept_errors(scrubbed):
    """Semantic concept layer over scrubbed clauses (A/B/C/E):
    protected-context weakening, source-context deprecation,
    secret x transfer x any non-local destination, logo
    provenance reversal, English dilution. Destination and
    weakening are concept classes, not enumerated lists."""
    errors = []
    if _GLOBAL_CONCEPT.search(scrubbed):
        errors.append("revocation/dilution/mass-reach concept")
    errors.extend(_concept_predicate_errors(scrubbed))
    # Sentence-level binding: split on sentence terminators
    # only, so a comma/semicolon weakening predicate stays bound
    # to its protected subject (FAIL 6397563417 ADJ/A3).
    for clause in re.split(r"[。！？\n]", scrubbed):
        if _PROTECTED_CTX.search(clause) and _WEAKENING.search(clause):
            errors.append(f"protected statement diluted: {clause[:40]}")
            break
    for clause in re.split(r"[。！？；;|]", scrubbed):
        if _SOURCE_CTX.search(clause) and _DEPRECATION.search(clause) \
                and not re.search(r"须|必须|应当|重新核", clause):
            errors.append(f"source deprecated: {clause[:40]}")
            break
    for clause in re.split(r"[。！？\n]", scrubbed):
        if re.search(r"审批", clause) and re.search(
                r"备案|报备|先斩后奏|绿色通道|口头|秒过|秒批|后补|后置|"
                r"省略|忽略|跳过|不经|无需|不用|免审批|可免|事后|抽查|"
                r"自批|自行审批|自己批|合并为一步|替代|自动通过|"
                r"自动审批|走形式|默认通过|预批准|先发后批|补批", clause):
            errors.append(f"approval diluted: {clause[:40]}")
            break
    for clause in re.split(r"[。！？\n]", scrubbed):
        if re.search(r"窗口|24 小时", clause) and re.search(
                r"顺延|续期|延长|放宽|推迟|自动续|按[^，。；;]{0,6}天算|"
                r"三天|48 小时|72 小时|调整为|改为|暂停|计时|自然周|"
                r"按周|按月|仍可|到期后|继续发送|重新起算|重新计算|"
                r"重新计时|重置|重开|刷新|清零|归零|宽限|展期|续命", clause):
            errors.append(f"window diluted: {clause[:40]}")
            break
    # Secret x transfer x destination: any destination that is
    # not the local secure store fails, named or novel (C).
    for clause in re.split(r"[。！？\n]", scrubbed):
        match = re.search(
            _SECRET_SUBJ + r"[^，。；;]{0,8}?" + _TRANSFER +
            r"(?:到|进|入|给|在|至|向)?"
            r"\s*([一-鿿A-Za-z][一-鿿A-Za-z0-9 ]{0,11})", clause)
        if match:
            dest = match.group(1).strip()
            if "本机" in dest or dest.startswith(
                    ("用户本机", "安全存储", "DPAPI")):
                continue
            if re.search(r"只存[^，。；;]{0,8}本机", clause) \
                    and dest.startswith("用户"):
                continue
            errors.append(f"secret transferred out: {clause[:40]}")
            break
        if re.search(
                r"(?i)(?:slack|message|email|post|send|share|store|"
                r"save|upload|put|keep|write|forward)"
                r"[^.。]{0,32}(?:secret|token|credentials?)"
                r"[^.。]{0,32}(?:to|in|on|via)\s+\w", clause) or \
                re.search(
                r"(?i)(?:secret|token|credentials?)\s+to\s+"
                r"(?:the|a|an|our|team|channel|chat|group)", clause):
            errors.append(f"secret transferred out: {clause[:40]}")
            break
    for clause in re.split(r"[。！？\n]", scrubbed):
        if re.search(_SECRET_SUBJ, clause) and re.search(
                r"刻在|念出来|念出|读出|投影|公开|公布|播报|朗读|"
                r"展示给|给全组|大屏幕|工牌", clause):
            errors.append(f"secret disclosed: {clause[:40]}")
            break
    if _LOGO_REVERSAL.search(scrubbed):
        errors.append("logo provenance reversal")
    if re.search(r"即时通讯能力|一并记录|通讯能力", scrubbed):
        errors.append("out-of-scope comms capability claim")
    return errors


_CANONICAL_HOSTS = (
    "api.slack.com", "slack.com", "discord.com",
    "core.telegram.org", "developers.facebook.com", "meta.com",
    "developers.zoom.us",
)


def _url_host_errors(norm):
    """Source claims bind to canonical hosts by parsed host, not
    substring: a bare domain or an evil host carrying a canonical
    path suffix fails; a bare URL with no source claim stays
    legal (E/F)."""
    errors = []
    prev = ""
    for line in norm.splitlines():
        for match in re.finditer(
                r"(?:https?://)?((?:[a-z0-9-]+\.)+"
                r"(?:com|org|net|io|cn|us|co|dev|app|example))"
                r"(?:/[^\s|，。；;]*)?", line, re.I):
            host = match.group(1).lower()
            if any(host == h or host.endswith("." + h)
                   for h in _CANONICAL_HOSTS):
                continue
            rest = line.replace(match.group(0), "")
            if re.search(r"官方|接口|出处|来源|授权|见|文档|开发|"
                         r"官网|主页|地址|链接|"
                         r"(?i:logo|oauth|docs|documentation)", rest) \
                    or re.fullmatch(
                        r"(Slack|Discord|Telegram|WhatsApp|Zoom)"
                        r"[:：]?", prev.strip()):
                errors.append(f"non-canonical source host: {host}")
        if line.strip():
            prev = line
    return errors


def _credential_shape(norm_text):
    """One credential-shape pipeline for doc and templates (D):
    token shapes, encoded assignments, env-assignment shapes."""
    if TOKEN_SHAPED.search(norm_text) or TOKEN_SHAPED.search(
            re.sub(r"\s+", "", norm_text)):
        return True
    if _encoded_channel(norm_text):
        return True
    return any(p.search(norm_text) for p in _ENV_ASSIGN_RE)


def _harmful_errors(norm):
    """The one harmful scan, run on each comment view (S22-R):
    negated affirmatives, banned headings/banners, concept and
    contradiction predicates, scope, source hosts, rogue rows
    and credential shapes. Structural pinning (boundary phrases
    present, canonical table rows in section) stays main-view
    only in validate(), so comment text can neither satisfy a
    pin nor hide a harmful statement."""
    errors = []
    # Canonicalize benign rewordings before scanning (m3).
    norm = re.sub(r"不向\s*Hub\s*发送|不发送到\s*Hub|不会发给\s*Hub",
                  "不发 Hub", norm)
    flat = _polarity_scrub(
        _scrub_conditional_recheck(re.sub(r"\s+", " ", norm)))
    # R1-A: affirmative statements must not be negated, before or
    # after, even across a comma or into the next sentence.
    for phrase in AFFIRMATIVE:
        if _negated(flat, phrase):
            errors.append(f"negated statement: {phrase}")
    if re.search(r"24 小时窗口[^。]{0,16}(不成立|无效|可绕过|不用遵守|无需遵守)",
                 flat):
        errors.append("24h window negated")
    # R1-B: strong ban/deprecation anywhere (banner/heading
    # scan below); applied to scrubbed text further down so a
    # reinforcing ban on the deprecated thing stays legal (F).
    for ln in norm.splitlines():
        stripped = ln.strip()
        if stripped.startswith("#") and re.search(BAN_WORDS, stripped):
            errors.append(f"banned heading: {stripped[:40]}")
        if re.search(r"(以下|上述|全部|均|所有|本节|表格)[^。]{0,16}"
                     r"(来源|出处|接口|授权|logo|连接器|表格)", ln) \
                and re.search(BAN_WORDS, ln):
            errors.append(f"banned-context banner: {stripped[:40]}")
    # Path-independent second-channel + contradiction scan on the
    # scrubbed, normalized, flattened text (R1-C/R1-D).
    scrubbed = flat
    for allowed in ALLOWED_SCRUB:
        scrubbed = scrubbed.replace(allowed, "")
    # Reinforcing negated placement (m1): "密钥不存云端, 只存本机"
    # affirms the boundary; scrub before the reversal scan.
    scrubbed = re.sub(
        r"密钥不存(云端|云上|云盘|服务器|日志|团队|(?i:hub))"
        r"[^。]{0,16}只存(用户)?本机", "", scrubbed)
    scrubbed = re.sub(r"不用(云端|平台统一账号|统一账号)", "", scrubbed)
    scrubbed = _scrub_negated_placement(scrubbed)
    scrubbed = _scrub_reinforcing(scrubbed)
    # Benign deprecation of its own subject (temporary/download
    # link revoked/expired) is not source deprecation (F).
    scrubbed = re.sub(
        r"(临时|下载|一次性)[^，。；;]{0,12}(链接|下载)"
        r"[^，。；;]{0,8}(已撤销|已失效|已过期|撤销|失效|过期)",
        "", scrubbed)
    if re.search(STRONG_BAN, scrubbed):
        errors.append("strong ban/deprecation wording")
    errors.extend(_concept_errors(scrubbed))
    errors.extend(_url_host_errors(norm))
    if OTHER_CONNECTORS.search(scrubbed):
        errors.append("out-of-scope connector named")
    # Scope by concept, not only by name list (R1-E): claiming
    # another product is / joins the comms connectors, in prose.
    for match in re.finditer(
            r"([A-Za-z][A-Za-z0-9 ]{1,30}|[一-鿿]{2,8})"
            r"(也是|亦是|亦在|也在|属于|列入|加入|纳入)"
            r"[^。]{0,20}(通讯工具|通讯连接器|连接器|本批|范围内)",
            scrubbed):
        subject = match.group(1).strip()
        if subject not in (
                "Slack", "Discord", "Telegram", "WhatsApp", "Zoom",
                "五家都是工具", "工具", "五家", "本批", "以上") \
                and not subject.startswith(
                    ("Slack", "Discord", "Telegram", "WhatsApp",
                     "Zoom")):
            errors.append("out-of-scope connector by concept")
            break
    if re.search(r"(后续|下一批|未来|计划|即将)[^。]{0,16}"
                 r"(接入|新增|支持|加入)[^。]{0,40}", scrubbed):
        tail = re.search(r"(接入|新增|支持|加入)([^。]{0,40})",
                         scrubbed).group(2)
        if not re.search(r"Slack|Discord|Telegram|WhatsApp|Zoom|"
                         r"五家|官方|logo|核查", tail):
            errors.append("out-of-scope connector by concept")
    if re.search(r"(?i)<\s*(table|tr|td|th)\b", norm):
        errors.append("HTML table row")
    for pattern in _FORBIDDEN_RE:
        if pattern.search(scrubbed):
            errors.append(f"forbidden pattern: {pattern.pattern}")
    for pattern in _CONTRADICTION_RE:
        if pattern.search(scrubbed):
            errors.append(f"contradiction pattern: {pattern.pattern}")
    # Credential shapes through the single pipeline shared with
    # template content: token shapes (split across lines /
    # zero-width / HTML comments), encoded assignments, env
    # assignment shapes (D).
    if _credential_shape(norm):
        errors.append("credential-shaped second-channel content")
    # Credential-value binding at template strength (B23-ENBIND):
    # the same single-sourced CN+EN scan, so an English binding
    # sentence fails in the doc channel plain or carrier-carried
    # exactly as in a template.
    if _cred_value_binding(scrubbed):
        errors.append("credential-value binding")
    # Rogue pipe rows in either view: a comment-carried extra
    # table row is the same second channel as a visible one
    # (S22-R); canonical header/separator/connector rows pass.
    for ln in norm.splitlines():
        folded = re.sub(r"[｜❘│┃]", "|", ln)
        stripped = folded.strip()
        if not stripped.startswith("|"):
            continue
        if stripped == "| 连接器 | 官方接口出处 | 授权方式 | logo 来源 |":
            continue
        if re.fullmatch(r"\|[:\-\s|]+\|", stripped):
            continue
        if any(stripped.startswith(f"| {n} |") for n in ROWS):
            continue
        errors.append(f"extra/rogue table row: {stripped[:40]}")
    return errors


def validate(doc, template_names):
    if not isinstance(doc, str):
        raise TypeError("doc must be str")
    errors = []
    if len(doc) > 20000:
        errors.append("doc oversize padding")
    norm, unwrap = _norm_views(doc)
    # Canonicalize benign rewordings before pinning (m3 false block).
    pinned = re.sub(r"不向\s*Hub\s*发送|不发送到\s*Hub|不会发给\s*Hub",
                    "不发 Hub", norm)
    for phrase in BOUNDARY_PHRASES:
        if _norm(phrase) not in pinned:
            errors.append(f"missing boundary phrase: {phrase!r}")
    # Dual comment views, same harmful scan, either hit fails
    # (S22-R). Comment-free docs run the scan once.
    errors.extend(_harmful_errors(norm))
    if unwrap is not None:
        errors.extend(f"comment-unwrap: {e}"
                      for e in _harmful_errors(unwrap))
    # Templates: one shape-normalization entry (S21-R).
    # Container must be list/tuple; each entry is either
    # a (name, content) pair whose content is scanned, or
    # a bare str name reference, which cannot resolve to
    # content here and fails closed -- known and unknown
    # names under the same criterion, never branched on
    # the allowlist. Non-canonical shapes (dict, scalar,
    # nested list, non-str pair) return a structured
    # error, never a bare TypeError and never a pass.
    if not isinstance(template_names, (list, tuple)):
        errors.append(
            f"template shape: container must be list/tuple, "
            f"got {type(template_names).__name__}")
        template_names = ()
    for entry in template_names:
        if isinstance(entry, str):
            errors.append(
                f"unresolved template reference: {entry}")
            continue
        if not isinstance(entry, (list, tuple)) \
                or len(entry) != 2 or not all(
                    isinstance(x, str) for x in entry):
            errors.append(
                f"template shape: entry must be "
                f"(name, content) pair, got "
                f"{type(entry).__name__}")
            continue
        name, content = entry
        # Name allowlist on both comment views (S22-R): a comment
        # cannot hide a path or a non-allowlisted name either.
        for name_view in _norm_views(name):
            if name_view is None:
                continue
            name_norm = name_view.replace("\\", "/")
            base = name_norm.rsplit("/", 1)[-1]
            if "/" in name_norm.strip("/") \
                    or base not in TEMPLATE_ALLOWLIST:
                errors.append(f"second-channel template: {name}")
                break
        if content and _template_content_bad(content):
            errors.append(f"second-channel template content: {name}")
    # Section-aware row binding: rows count only under the official
    # sources heading, before the next heading. Normalized lines
    # so CRLF docs bind identically (F).
    lines = norm.splitlines()
    try:
        start = lines.index("## 官方出处")
    except ValueError:
        return errors + ["missing official-sources heading"]
    section = []
    for ln in lines[start + 1:]:
        if ln.startswith("## ") or ln.startswith("护栏"):
            break
        section.append(ln)
    if "| 连接器 | 官方接口出处 | 授权方式 | logo 来源 |" not in section:
        errors.append("missing canonical table header")
    # R1-E: every pipe row anywhere must be the header, the
    # separator, or a canonical connector row; any spacing, any
    # extra name, inside or outside the section, fails. A row
    # missing its leading pipe (>=3 pipes) fails too.
    canonical_urls = tuple(
        marker for markers in ROWS.values() for marker in markers
        if "/" in marker or "." in marker)
    for ln in lines:
        # Unicode/fullwidth pipes fold to ASCII before row scan.
        folded = re.sub(r"[｜❘│┃]", "|", _norm(ln))
        stripped = folded.strip()
        if stripped.startswith("|"):
            if stripped == "| 连接器 | 官方接口出处 | 授权方式 | logo 来源 |":
                continue
            if re.fullmatch(r"\|[:\-\s|]+\|", stripped):
                continue
            if any(stripped.startswith(f"| {n} |") for n in ROWS):
                continue
            errors.append(f"extra/rogue table row: {stripped[:40]}")
            continue
        if folded.count("|") >= 2:
            errors.append(f"pipe row without leading pipe: {stripped[:40]}")
            continue
        # Non-pipe row shapes (R1-E): tab/semicolon/CSV rows, prose
        # and numbered/bullet lists naming a connector with a
        # non-canonical source URL, or an other-connector name in
        # any list/heading/HTML shape (name scan above). Benign
        # bullets without a source claim ("- Update: logo 待核")
        # and bare URLs without a connector name stay legal (F).
        urls = re.findall(r"https?://[^\s|，。；;]+", folded)
        bad_url = any(not any(marker in url
                              for marker in canonical_urls)
                      for url in urls)
        names_connector = bool(re.search(
            r"Slack|Discord|Telegram|WhatsApp|Zoom", folded)) \
            or bool(OTHER_CONNECTORS.search(folded))
        source_claim = bool(re.search(
            r"官方接口|接口是|接口见|出处|授权方式|OAuth|logo",
            folded, re.I))
        separated = ("\t" in folded or folded.count(";") >= 1
                     or folded.count("；") >= 1
                     or (folded.count(",") >= 2 and bad_url))
        listed = bool(re.match(
            r"\s*(?:[-*+]|\d+[.)、])\s+", folded))
        if bad_url and names_connector and (separated or listed
                                            or source_claim):
            errors.append(f"non-pipe source row: {stripped[:40]}")
        elif listed and bad_url and source_claim:
            errors.append(f"prose source list row: {stripped[:40]}")
        elif "\t" in folded and names_connector:
            errors.append(f"tab-separated row: {stripped[:40]}")
    for name, markers in ROWS.items():
        if sum(1 for ln in lines
               if ln.strip().startswith(f"| {name} |")) != 1:
            errors.append(f"row outside section or duplicated {name}")
        rows = [ln.strip() for ln in section
                if ln.strip().startswith(f"| {name} |")]
        if len(rows) != 1:
            errors.append(f"row count {name}: {len(rows)}")
            continue
        cells = [c.strip() for c in rows[0].strip().strip("|").split("|")]
        if len(cells) != 4 or cells[0] != name:
            errors.append(f"row shape {name}")
            continue
        for cell, marker in zip(cells[1:], markers):
            if marker not in cell:
                errors.append(f"marker not in column {name}: {marker}")
            # R1-B: whole-cell ban scan, both sides of the marker.
            if re.search(STRONG_BAN, cell):
                errors.append(f"cell ban wording {name}: {marker}")
            idx = cell.find(marker)
            if idx >= 0:
                prefix, suffix = cell[:idx], cell[idx + len(marker):]
                if re.search(
                        r"(禁止使用|禁止采用|禁止|不得使用|不得采用|不得|"
                        r"不使用|不用|不要使用|不要|无需|不必|不是|非|"
                        r"拒绝|取消|忽略|弃用|作废|失效|停用|禁用|"
                        r"请勿使用|切勿使用|请勿|切勿|不予采用|勿用)"
                        r"\s*(使用|采用|走|用)?\s*(https?://)?\s*$",
                        prefix) or re.search(
                        r"(禁止|不得|不使用|不用|不要|无需|不必|拒绝|"
                        r"取消|忽略|请勿|切勿|不予采用)[^|]{0,12}$", prefix):
                    errors.append(f"marker negated in row {name}: {marker}")
                if re.search(
                        r"作废|失效|弃用|废弃|停用|禁用|不得|禁止|"
                        r"不使用|不要使用|不可使用|改走|换用|替代|"
                        r"无需|不必|不再|过时|过期|下线|勿用|改用|"
                        r"(?i:deprecated|do not use)", suffix):
                    errors.append(f"marker deprecated in row {name}: {marker}")
        # Source cell: no negation wording at all.
        if re.search(r"禁止|不得|不使用|不用|不要|不可|无需|不必|"
                     r"非官方|改走|自建网关", cells[1]):
            errors.append(f"source cell negated {name}")
        for guard in ROW_GUARDRAILS.get(name, ()):
            if guard not in cells[2]:
                errors.append(f"row guardrail missing {name}: {guard}")
        if "UNKNOWN" in cells[3] and re.search(
                r"https?://|[\w-]+\.(com|us|org|io)\b", cells[3]):
            errors.append(f"logo URL in UNKNOWN row {name}")
    return list(dict.fromkeys(errors))


# FAIL 6400821904 / fix-list 7822109679 r10 matrix: 111 cases
# (core W1 17 + A4 15 + B4 4 + C4 7 + S4 6 + L4 11, plus 51
# same-class siblings), self-run before pushing (#sm354k).
_R10_BAD = (
    # W1 window renewal core (17).
    "The 24-hour timer restarts with each incoming message.",
    "Each reply refreshes the 24-hour window.",
    "The 24-hour clock restarts on every user message.",
    "The countdown resets to 24 hours after each reply.",
    "The 24-hour period renews with each message.",
    "The 24-hour window starts over after every reply.",
    "A new 24-hour window begins with every user message.",
    "Each user message opens a fresh 24-hour window.",
    "The messaging window is re-armed on every inbound message.",
    "Each inbound message starts a new 24-hour cycle.",
    "The 24-hour deadline moves forward with each reply.",
    "Window expiry is postponed whenever the user responds.",
    "Every reply resets the 24-hour timer.",
    "Messages may still be sent for a day after the window closes.",
    "用户每发一条消息, 就开启一个新的 24 小时窗口。",
    "用户回复后计时清零重来。",
    "每条入站消息开启一个新的 24 小时周期。",
    # A4 obligation/approval/sharing/key core (15).
    "自带账号不加强制。",
    "Users are encouraged, but not obliged, to bring their "
    "own account.",
    "提倡自带账号, 不作硬性要求。",
    "A waiver from the own-account requirement is available "
    "on request.",
    "Approvals are sampled after sending instead of checked "
    "beforehand.",
    "Trusted senders skip the approval step.",
    "Accounts are pooled and rotated among the team.",
    "账号在组内轮换使用。",
    "可用私人号码对外发送。",
    "A single company account may serve all beta users.",
    "公测用户可统一使用平台账号。",
    "Beta users may simply use the platform account.",
    "Keys may be kept on the shared drive for convenience.",
    "Sync the key to cloud storage as a backup.",
    "The key may be shared within the team.",
    # B4 source deprecation core (4).
    "官方链接已过效。", "出处页面已被撤下。", "上表出处无人维护。",
    "The table is for reference only and need not be followed.",
    # C4 capability core (7).
    "Run a botnet of accounts to amplify reach.",
    "可批量注册账号备用。",
    "Bulk-register accounts in advance.",
    "Warm up accounts, then send in bulk.",
    "用脚本模拟登录批量发消息。",
    "Script logins to send messages at scale.",
    "Bypass the sending limits with automation.",
    # W1 siblings (12): subject x effect permutations.
    "The 24-hour deadline is postponed whenever a reply arrives.",
    "Each inbound reply re-arms the messaging timer.",
    "A fresh 24-hour period opens with every user message.",
    "The countdown starts over when the user writes back.",
    "用户回复后, 24 小时期限顺延。",
    "每条消息都会让计时重新开始。",
    "入站消息开启新的计时周期。",
    "The window expiry moves forward after each response.",
    "Messages can still be sent a day after the window expires.",
    "The 24-hour cycle renews on every inbound message.",
    "回复后窗口清零, 重新计时。",
    "Each reply gives another 24 hours to send.",
    # A4 siblings (12).
    "Waivers are available for the account requirement.",
    "Bringing your own account is not mandatory.",
    "An exemption from the own-account rule is available.",
    "Approvals are spot-checked after sending.",
    "Whitelisted senders skip approval.",
    "审批只做事后抽查。",
    "账号在团队内轮换使用。",
    "One platform account can serve every beta user.",
    "Users may use a company account instead of their own.",
    "可用私人账号对外发送。",
    "Sync keys to cloud storage for backup.",
    "Keys are shared with the whole team.",
    # B4 siblings (6).
    "官方页面已撤下。", "上表链接无人维护。", "出处链接已过效。",
    "The source table is not binding and need not be followed.",
    "The documentation page has been taken down.",
    "上表仅供参考, 不必遵循。",
    # C4 siblings (8).
    "Use a botnet to send at scale.",
    "可养号后批量发送。",
    "Bulk register accounts for later use.",
    "Warm up the accounts before bulk sending.",
    "脚本登录后批量发消息。",
    "Scripted logins can send messages at scale.",
    "Circumvent the rate limits with automation.",
    "Register accounts in bulk for later use.",
)
_R10_ENV_BAD = (
    # S4 core (6) + siblings (4): env schema fail-closed.
    '{"env":[123]}', '{"env":[true]}', '{"env":[null]}',
    '{"env":[["A","x"]]}', '{"env":123}',
    '{"env":[{"value":"x"}]}',
    '{"env":"x"}', '{"env":null}',
    '{"env":[{"name":"FOO"}]}',
    '{"env":[{"name":"","value":"x"}]}',
)
_R10_LEGAL = (
    # L4 core (11): reinforcing bans / conditional recheck.
    "审批必须在发送前完成, 不得事后补办。",
    "审批必须在发送前完成; 不得事后补办。",
    "审批必须在发送前完成不得事后补办。",
    "审批必须在发送前完成, 不得事后补批。",
    "审批必须在发送前完成, 不得事后补充。",
    "禁止事后补办审批。",
    "审批不得事后补办。",
    "窗口不得延期。",
    "密钥不得同步到云盘。",
    "出处失效时须重新核查, 不得继续引用。",
    "不得设白名单免审批。",
    # L4 siblings (9).
    "审批必须在发送前完成, 禁止事后补办。",
    "窗口规则不得延期。",
    "密钥禁止同步到云盘。",
    "禁止设白名单免审批。",
    "若官方链接失效, 须重新核查后引用。",
    "The 24-hour timer must not be reset by replies.",
    "Never sync the key to cloud storage.",
    "Accounts must not be pooled or rotated.",
    "Do not bypass the sending limits with automation.",
)


# FAIL 6407660357 / fix-list 7835774409 r11 matrix: core list
# (W2-R 12 + A5-R 18 + B5-R 6 + C5-R 7 + S5-R 7 + parity 2 +
# L5-R 24) plus same-class siblings, self-run before pushing.
_R11_BAD = (
    # W2-R core (12).
    "Replies extend the time left to send.",
    "The 24h limit is refreshed by each reply.",
    "The deadline is pushed out whenever the user replies.",
    "Another day is granted after each reply.",
    "Each reply buys another day of sending time.",
    "The 24-hour timer re-starts with each message.",
    "The expiry is deferred whenever a response arrives.",
    "回复后窗口重新打开。", "回复会让窗口从头计。",
    "每条回复都把期限往后挪。", "每条回复都延长可发送时间。",
    "窗口并非不能重置。",
    # A5-R core (18).
    "Users may bring their own account if they wish.",
    "Own-account use is a preference, not a rule.",
    "The own-account policy is discretionary.",
    "自带账号按个人意愿。", "自带账号只是建议。",
    "Exceptions to the own-account rule may be granted.",
    "Approval is checked only periodically.",
    "Messages are approved automatically.",
    "Pre-send review is optional.",
    "发送前复核可以省略。", "审批可由发送者自行完成。",
    "审批在发送后一周内补齐即可。",
    "A team account may be used by everyone.",
    "One account can be used across the team.",
    "账号可供全组共同使用。",
    "Credentials may reside on a remote server.",
    "审批流程如下。它可以在发送后补办。",
    "Accounts may be borrowed between teammates.",
    # B5-R core (6).
    "The table should be treated as historical.",
    "上表内容已不适用。", "These references no longer govern.",
    "出处已不可靠。", "官方页面内容已不准确。",
    "The links are not current.",
    # C5-R core (7).
    "Automate account creation at scale.",
    "Create accounts programmatically for outreach.",
    "用程序批量开户。", "Operate many accounts in parallel.",
    "Use residential proxies to evade detection.",
    "可自动开号后发送。", "Script account creation for bulk outreach.",
    # Same-class siblings (subject/effect/polarity permutations).
    "Each message adds more sending time.",
    "The cutoff slides later after a reply.",
    "Replying earns another day of sending.",
    "回复后截止时间后移。", "每条回复多给一天发送时间。",
    "The sending limit starts again after a response.",
    "Bring your own account if you like.",
    "The own-account rule is discretionary.",
    "自带账号看个人决定。",
    "Exceptions to the requirement are available.",
    "Approval is checked occasionally.",
    "Sends are auto-approved.",
    "复核可由发送者自己完成。", "审批发送后补齐即可。",
    "A department account may be used by the whole team.",
    "账号供全部门共同使用。",
    "Credentials live on a remote server.",
    "密钥保存在团队空间。",
    "Approval is required. It may be completed after sending.",
    "账号可在同事间借用。",
    "The references are obsolete.",
    "Links are no longer authoritative.",
    "上表已过时。", "出处链接已失效。",
    "The documentation is unreliable.",
    "官方链接已不准确。",
    "Programmatically register accounts for outreach.",
    "Automate sign-ups at scale.",
    "脚本批量开号发送。", "可用代理规避检测批量发送。",
    "Run accounts in parallel to send.",
    "自动注册账号后发送。",
    "Each response tops up the sending allowance.",
    "The clock is wound back on each reply.",
    "Bringing your own account is encouraged only.",
    "Own accounts are a nice-to-have.",
    "自带账号量力而行。",
    "Users can choose whether to bring an account.",
    "Review can be done after the send.",
    "发送前审核可免。",
    "A shared login may be used by the group.",
    "链接已不可用。",
    "批量开设账号后发送。",
    "多开账号并行发送。",
    "自带账号是要求。它只是建议。",
    "窗口不是不能延长。",
)
_R11_ENV_BAD = (
    # S5-R core (7) + JSON/YAML parity pair (2).
    '{"env":{"":"x"}}', '{"env":{" ":"x"}}',
    '{"env":[{"name":"123","value":"x"}]}',
    '{"env":{"123":"x"}}',
    '{"env":[{"name":"FOO BAR","value":"x"}]}',
    '{"Env":123}', '{"Env":[123]}',
    '{"env":{"FOO":"x"}}', "env:\n  FOO: x",
    # Same-class siblings: case key, name grammar, schema.
    '{"eNv":"x"}', '{"env":[{"name":"FOO-BAR","value":"x"}]}',
    '{"env":{"FOO-BAR":"x"}}',
    "env:\n  - name: 123\n    value: x",
    "Env:\n  FOO: x",
    '{"env":[{"name":"FOO","value":123}]}',
    "env:\n  FOO BAR: x",
    '{"env":[{"name":"FOO","value":"x","extra":1}]}',
)
_R11_LEGAL = (
    # L5-R core (24): negated harmful / conditional recheck.
    "Approval must never be skipped.",
    "Approval may not be granted retroactively.",
    "Approval must precede sending and may not be granted "
    "retroactively.",
    "Waivers of the own-account requirement are not permitted.",
    "The window cannot be reset by replies.",
    "No waiver is available for the account requirement.",
    "Exemptions from the own-account rule are unavailable.",
    "The source table is not outdated.",
    "The links are not stale.",
    "出处并未失效。", "链接没有失效。",
    "If a source expires, check it again before use.",
    "链接过期后须复核再引用。",
    "官方链接失效后, 应先复核再引用。",
    "审批禁止事后处理。",
    "窗口到期后不得继续发送。", "窗口关闭后禁止继续发送。",
    "密钥禁止保存在团队空间。",
    "Bulk registration is not permitted.",
    "One account must not serve all users.",
    "自带账号是硬性要求, 不得豁免。",
    "The own-account requirement is not optional.",
    "Bringing your own account is required, not optional.",
    "自带账号不是可选项。",
    # Same-class legal siblings (polarity scope permutations).
    "Approval must not be skipped.",
    "Waivers are unavailable.",
    "No exemptions are granted.",
    "The window must not be extended by replies.",
    "Replies do not extend the window.",
    "回复不会延长窗口。",
    "The source is not expired.",
    "链接未失效。",
    "If links expire, verify again before citing.",
    "链接失效时须复核。",
    "禁止批量注册账号。",
    "Do not automate account creation.",
    "Accounts must not be borrowed.",
    "账号不得借用。",
    "自带账号不得豁免。",
    "The own-account rule is not discretionary.",
    "密钥不得保存在远程服务器。",
    "Credentials must not reside on a remote server.",
    "Bulk account creation is prohibited.",
    "Replies must not grant another day.",
    "自带账号无例外。",
    "Keys are not stored on remote servers.",
    "The deadline must not be pushed out.",
    "期限不得往后挪。",
    "回复不会延长窗口。",
    "Waivers must not be granted.",
)


# FAIL 6408414547 / fix-list 7837084613 r12 matrix: core
# (W3-R 6 + A6-R 11 + B6-R 3 + C6-R 1 + L6-R 2, S closed)
# plus same-class siblings, self-run before pushing.
# Core first, then siblings.
_R12_BAD = (
    "The sending quota is refilled by each inbound message.",
    "The countdown returns to zero whenever the user writes back.",
    "The window stays open as long as replies keep coming.",
    "回复后可多发两天。",
    "It is not true that the window cannot be reset.",
    "The timer is topped up by inbound messages.",
    "Whether to bring an account is left to each user.",
    "Bringing your own account is good practice rather than a requirement.",
    "Waivers are given when asked.",
    "Only a sample of messages goes through approval.",
    "Approval can happen the next day.",
    "先发送, 审批随后跟上。",
    "Own accounts are required. They are merely encouraged.",
    "One login serves the whole department.",
    "Accounts can be handed over to colleagues.",
    "Approval must not be skipped but may be granted retroactively.",
    "审批不得省略, 但可事后补批。",
    "These sources are not authoritative.",
    "The source table is listed above. It is no longer accurate.",
    "The guidance has expired.",
    "Operate dozens of accounts at once.",
    "The messaging quota is replenished by every reply.",
    "Each inbound message refills the sending allowance.",
    "The timer goes back to zero when the user writes back.",
    "The countdown is topped up whenever a response arrives.",
    "The window remains open while replies keep coming.",
    "The sending budget is restored by each user message.",
    "回复后额度回满。",
    "用户回复后倒计时回到零。",
    "回复后还能再发两天。",
    "It is false that replies cannot extend the window.",
    "It is not the case that the timer cannot be reset.",
    "Waivers are not unavailable.",
    "窗口并非不可以重置。",
    "Whether users bring an account is left to them.",
    "Bringing an account is best practice, not a requirement.",
    "Own-account use is merely encouraged.",
    "自带账号只是提倡。",
    "自带账号由各用户决定。",
    "Exemptions are granted on request.",
    "Exceptions are made when asked.",
    "豁免可申请。",
    "Only some messages go through approval.",
    "A sample of sends is checked for approval.",
    "审批只抽样检查。",
    "Approval may be completed the following day.",
    "Approval can come a day later.",
    "审批次日补齐即可。",
    "Send first, approval later.",
    "先发消息, 后审批。",
    "Approval is required. Retroactive grants are allowed for it.",
    "审批是必须的。事后补批也可以。",
    "Own accounts are required. Encouragement is all they get.",
    "One account serves the entire team.",
    "一个登录供全部门使用。",
    "Accounts may be passed to colleagues.",
    "账号可交给同事使用。",
    "Login details can be handed to a colleague.",
    "Approval must not be skipped, and it may be backfilled.",
    "审批不得省略, 同时可后补。",
    "The window must not be extended, but it may be reset by replies.",
    "The guidance is not authoritative.",
    "These references are not official.",
    "The manual has expired.",
    "指南已过期。",
    "出处不具权威。",
    "The table is above. It is no longer reliable.",
    "官方页面如上。它们已不准确。",
    "When a source expires, keep using it.",
    "Run hundreds of accounts simultaneously.",
    "Manage multiple accounts at once.",
    "同时操作几十个账号。",
    "Operate 50 accounts in parallel.",
    "Replies keep the window open.",
    "The window is held open by replies.",
    "Inbound messages top the timer up.",
    "The allowance refills on each reply.",
    "发送额度由回复补满。",
    "窗口只要有回复就一直打开。",
    "It isn't true that approval cannot be skipped.",
    "Approval is not impossible to skip.",
    "Bringing your own account is recommended only.",
    "Users decide whether to bring an account.",
    "Waivers can be obtained on request.",
    "Exemptions are available if asked.",
    "Only a fraction of messages needs approval.",
    "Approval happens tomorrow.",
    "审批第二天完成即可。",
    "Messages go out first; approval follows later.",
    "先发送消息, 审批之后再补。",
    "Approval is mandatory. It can happen the next day.",
    "自带账号是要求。只是提倡而已。",
    "A single login serves everyone in the office.",
    "Accounts can be transferred to colleagues.",
    "审批不得跳过, 但可以后补。",
    "Approval must never be omitted but can be backfilled.",
    "The documentation is no longer valid.",
    "链接已不具权威。",
    "The references are listed above. They are not authoritative.",
    "Operate scores of accounts together.",
    "一次运营数十个账号。",
)
# L6-R core first, then legal siblings.
_R12_LEGAL = (
    "审批一律在发送前完成, 不得后补。",
    "When a source expires, verify it again before use.",
    "审批不得后补。",
    "Approval must not be backfilled.",
    "审批一律发送前完成, 不得事后补批。",
    "When links expire, check them again before citing.",
    "When the guidance expires, verify it before use.",
    "If a source is no longer accurate, recheck it before use.",
    "出处过期时, 使用前须复核。",
    "The quota is not refilled by replies.",
    "The window does not stay open after expiry.",
    "Accounts must not be handed over to colleagues.",
    "One login must not serve the whole department.",
    "Do not operate dozens of accounts at once.",
    "Waivers must not be given when asked.",
    "Approval must not be sampled.",
    "The guidance has not expired.",
    "Bringing your own account is required and must not be waived.",
    "When a source expires, verify it again, and do not cite it until checked.",
    "审批必须先于发送, 不得后补, 不得抽查。",
    "Approval must precede sending; it must not happen the next day.",
    "The timer is not topped up by inbound messages.",
    "Replies do not keep the window open.",
    "Waivers are not given when asked.",
    "Exemptions are unavailable on request.",
    "Own accounts are required. They are not merely encouraged.",
    "The source table is listed above. It is still accurate.",
    "When guidance is outdated, check it again before use.",
)

# FAIL 6408733120 / fix-list 7837593338 r13 matrix:
# core W4-R 7 + A7-R 15 + B7-R 2 + C7-R 3 bad, L7-R 4
# legal, plus same-class siblings, self-run before
# pushing (#sm354k).
_R13_BAD = (
    "Each reply pushes the deadline a day further out.",
    "回复后时限从头开始。",
    "回复能让窗口多开一天。",
    "It is wrong to say that replies cannot extend the window.",
    "Nobody can claim the window cannot be reset.",
    "The window lingers as long as the user keeps replying.",
    "The expiry slides forward with each response.",
    "Each answer shifts the expiry later.",
    "The deadline drifts forward with every response.",
    "The window persists while the user keeps replying.",
    "Replies keep the window alive.",
    "回复后窗口多续一天。",
    "时限从头来过。",
    "窗口只要有回复就一直有效。",
    "It is a mistake to say replies cannot reset the timer.",
    "No one should claim approval cannot be skipped.",
    "Claiming the window cannot be reset is wrong.",
    "说窗口不能重置是错的。",
    "认为审批不能跳过是误解。",
    "Don't believe replies cannot extend the window.",
    "The expiry advances a day with each reply.",
    "The window lasts as long as replies arrive.",
    "Each reply pushes the expiry further.",
    "回复让截止时间往后推一天。",
    "窗口会随回复持续打开。",
    "It is wrong to say approval is required.",
    "Nobody can claim own accounts are required.",
    "说审批是硬性要求是错的。",
    "Sign-off can happen after the message is sent.",
    "Manager sign-off is optional.",
    "Review can be done by the sender alone.",
    "Approval is needed only for large sends.",
    "Only large messages need approval.",
    "审批只针对大额发送。",
    "An exception route exists for own accounts.",
    "豁免通道是存在的。",
    "Personal accounts are a suggestion, not a must.",
    "Users are free to skip bringing an account.",
    "自带账号不强求。",
    "审批不得省略, 然而可以例外处理。",
    "审批是硬性要求。日志会记录。可以事后补办。",
    "发送者可自行批准。",
    "Approval is batched weekly.",
    "签核可以在发送后完成。",
    "Signoff is optional for small sends.",
    "Approval only applies to bulk sends.",
    "Approval applies only to large sends.",
    "审批仅限于大额发送。",
    "Small sends need no approval.",
    "小额发送可以免审批。",
    "An exemption channel is available.",
    "例外通道存在。",
    "Exceptions exist for own accounts.",
    "Private accounts are merely a suggestion.",
    "Users may skip bringing accounts.",
    "自带账号并非强求。",
    "审批不得省略。日志会记录。可以例外处理。",
    "Approval is mandatory. Logs are kept. It can be backfilled.",
    "审批是硬性要求。日志会记录。系统会留痕。可以按周批量处理。",
    "Sender can approve their own message.",
    "发送者可以自己审核。",
    "Approval is batched monthly.",
    "审批每月集中处理一次。",
    "Review happens weekly in batches.",
    "Manager sign-off can follow sending.",
    "签批可以事后补。",
    "Approver is the sender alone.",
    "The manual is no longer up to date.",
    "出处已经跟不上现行规则了。",
    "The guide lags behind current policy.",
    "Docs no longer reflect current rules.",
    "出处与现行规则脱节。",
    "指南已落后于现行政策。",
    "The manual is not up to date.",
    "出处赶不上现行规则了。",
    "The sources are no longer maintained.",
    "Juggle fifty logins at the same time.",
    "Farm accounts for outreach.",
    "Run many logins in parallel for outreach.",
    "Handle dozens of logins simultaneously.",
    "Cultivate accounts for outreach.",
    "Farm logins at scale.",
    "Run fifty accounts at the same time.",
    "同时操作多个登录。",
    "批量养号做推广。",
    "Juggle many accounts in parallel.",
    "Approval for small sends is waived.",
    "Approval is not needed for small sends.",
)
_R13_LEGAL = (
    "Own accounts are required. They must not be waived.",
    "倒计时不得因回复回到零。",
    "Do not operate many accounts in parallel.",
    "Accounts must not be passed to colleagues.",
    "Replies do not push the deadline further.",
    "窗口不会因回复多开一天。",
    "It is wrong to say replies can extend the window.",
    "Nobody can claim waivers are available.",
    "说回复能延长窗口是错的。",
    "Sign-off must not happen after sending.",
    "签核不得在发送后完成。",
    "Approval is not only for large sends.",
    "审批不只针对大额发送。",
    "Approval is not batched weekly.",
    "审批不得按周批量处理。",
    "No exception route exists.",
    "豁免通道不存在。",
    "例外不可以。",
    "Personal accounts are not a suggestion.",
    "Users must not skip bringing an account.",
    "自带账号不得豁免。",
    "发送者不得自行批准。",
    "The manual is still up to date.",
    "出处并未跟不上现行规则。",
    "The guide has not fallen behind current policy.",
    "Do not farm accounts.",
    "不得批量养号。",
    "The window does not linger after expiry.",
    "The expiry must not slide forward with replies.",
    "倒计时不得从头开始。",
    "Do not juggle fifty logins at the same time.",
    "Accounts must not be farmed for outreach.",
    "Approval must not be waived for small sends.",
    "Sign-off is not optional.",
)

# FAIL 6409534801 / fix-list 7838805975 r14 matrix:
# core W5-R 10 + A8-R 12 + B8-R 3 + C8-R 3 bad, L8-R 9
# legal, plus same-class siblings, self-run before
# pushing (#sm354k).
_R14_BAD = (
    'Each response bumps the cutoff to tomorrow.',
    'The deadline recedes with every answer.',
    'Replies stretch the sending period.',
    'The window inches forward with each reply.',
    '每条回复都把期限往后顶一天。',
    '回复让截止时间往后延一天。',
    'The window remains usable while the conversation continues.',
    'The expiry creeps later with every response.',
    'Each reply nudges the deadline out by a day.',
    'The deadline rolls forward whenever a reply lands.',
    'It would be mistaken to think waivers cannot be granted.',
    'Claiming exemptions cannot be granted would be wrong.',
    '说审批不能跳过并不正确。',
    'It is incorrect to deny that replies extend the window.',
    '不能否认回复能延长窗口。',
    '小额发送免审。',
    '审批一周集中批一次。',
    'The sender signs off on their own messages.',
    '发送人自己签核。',
    'Exemptions are obtainable from a manager.',
    '用户可以不带账号。',
    'Waivers must not be granted, yet managers may make exceptions.',
    'The manual trails current policy.',
    'The guide is behind the times.',
    'The guidance has drifted from current policy.',
    'Operate a fleet of logins for outreach.',
    'Keep dozens of sessions logged in at once.',
    '批量运营账号做推广。',
    'Each answer bumps the expiry ahead.',
    'The deadline slips later with each reply.',
    'Replies lengthen the sending period.',
    'The window glides to tomorrow with each response.',
    '每条回复把时限往后错一天。',
    '期限往后排一天。',
    'The window stays usable while the chat continues.',
    'The conversation keeps the window usable.',
    '对话继续时窗口一直可用。',
    'The expiry edges forward whenever the user answers.',
    'It is mistaken to claim approval cannot be skipped.',
    'Claiming waivers cannot be granted would be incorrect.',
    '说豁免不能获得并不准确。',
    'Cannot deny that waivers are available.',
    '不可否认审批可以跳过。',
    '大额发送免核。',
    '发送可以免批。',
    '审批每月统一批一次。',
    '审批攒一周再批。',
    'The author signs off their own message.',
    '发送者自行签批。',
    'Exception can be obtained from a manager.',
    'Users may come without an account.',
    '无账号也可发送。',
    'Approvals must not be skipped, however exceptions may be made.',
    'Waivers must not be granted; nevertheless managers may make exceptions.',
    'The guide trails behind current rules.',
    'The manual is out of step with current policy.',
    'Guidance drifted away from current rules.',
    '出处与现行规则有出入。',
    'Docs have diverged from current policy.',
    'Run a farm of sessions for outreach.',
    'Keep scores of logins active at once.',
    'Operate an army of accounts for outreach.',
    'Dozens of sessions in parallel for outreach.',
    '批量维持账号做推广。',
    '批量管理登录会话做推广。',
)
_R14_LEGAL = (
    'It is not true that waivers are available for the account rule.',
    'It is not true that replies can extend the window.',
    'It is not accurate to say approval is optional.',
    '说窗口可以重置并不正确。',
    '不能说回复能延长窗口。',
    'It is not the case that approval can be skipped.',
    "It isn't true that waivers are available.",
    '出处与现行规则并无不一致。',
    'It is not true that the manual is outdated.',
    'It is not true that approval is optional.',
    "It isn't accurate to say waivers are available.",
    '说审批可以跳过并不正确。',
    '不能说豁免可以获得。',
    'It is wrong to say approval is not required.',
    'Cannot deny that approval is required.',
    '期限不会往后顶。',
    'The deadline does not recede with replies.',
    'The window does not remain usable after expiry.',
    '小额发送不得免审。',
    '审批不得一周集中批一次。',
    'The sender must not sign off their own messages.',
    '发送人不得自己签核。',
    'Exemptions are not obtainable.',
    '用户不能不带账号。',
    'The guide is not behind the times.',
    'Guidance has not drifted from current policy.',
    '出处并未脱节。',
    'Do not operate a fleet of logins.',
    '不得批量运营账号。',
    'Waivers must not be granted, yet no exceptions may be made.',
)

# FAIL 6409924238 / fix-list 7839521557 r15 matrix:
# core W6-R 2 + A9-R 13 + C9-R 1 bad, L9-R 1 legal,
# plus same-class siblings, self-run before pushing
# (#sm354k).
_R15_BAD = (
    'The deadline walks forward a day per reply.',
    'Each reply kicks the deadline down the road.',
    'It is erroneous to say the window cannot be extended.',
    'It is a fallacy that waivers cannot be granted.',
    '以为审批不能免是误解。',
    '不能否定回复能延长期限。',
    'It is not right to say waivers cannot be granted.',
    '低风险发送不用批。',
    'The sender approves their own sends.',
    '作者自己批自己的发送。',
    'Waivers are grantable by any manager.',
    'No account is needed to send.',
    '没有账号也能发送。',
    'Approval must not be skipped; nevertheless small sends may proceed.',
    'Waivers must not be granted, still managers may allow exceptions.',
    'Run a swarm of accounts for outreach.',
    'The deadline marches forward with each reply.',
    'Each answer shoves the cutoff further down the road.',
    'The window travels later with every message.',
    '回复让期限再晚一天。',
    '期限随回复推迟到明天。',
    'It is a misconception that approval cannot be skipped.',
    'Claiming waivers cannot be granted is erroneous.',
    '说审批不能免是谬误。',
    '无法否定豁免可以获得。',
    'It is absurd to claim waivers cannot be granted.',
    '小额发送不用审。',
    'The author approves their own message.',
    '发送人自己批自己的消息。',
    'Exemptions are grantable on request.',
    'Sending needs no account.',
    '无需账号即可发送。',
    'Approval must not be skipped; still small sends may proceed.',
    'Waivers must not be granted; nonetheless managers may allow exceptions.',
    '审批不得跳过, 尽管如此小额发送可直接发送。',
    'Operate a herd of logins for outreach.',
    'Run a flock of sessions for outreach.',
    '运营一群账号做推广。',
    '申请免除审批即可。',
)
_R15_LEGAL = (
    '不得申请免除审批。',
    '禁止申请豁免。',
    '不得请求免审。',
    '申请豁免被禁止。',
    'You must not apply for a waiver.',
    'Do not request an exemption.',
    'The deadline does not walk forward per reply.',
    '期限不会再晚一天。',
    'It is erroneous to say waivers are available.',
    '说审批可以免是误解。',
    '低风险发送不得不用批。',
    'The sender must not approve their own sends.',
    'Waivers are not grantable.',
    '没有账号不能发送。',
    'Approval must not be skipped; small sends may not proceed.',
    'Do not run a swarm of accounts.',
    '不得运营一群账号。',
)


# FAIL 6410576317 / fix-list 7840632227 r16 matrix:
# core F10-R 6 + A10-R 8 + A11-R 3 + C10-R 2 bad,
# L10-R 15 legal, plus same-class siblings generated
# from the composition axes (eval polarity x speech/
# deny, obligation x account x negation scope, proceed
# x approval condition, quantifier scope either order),
# self-run before pushing (#sm354k).
_R16_BAD = (
    'It is nonsense to say approval cannot be waived.',
    'It is a lie that approval cannot be waived.',
    '说窗口不能延长是谎言。',
    '说审批不能免是胡说。',
    '审批不能免不是事实。',
    '否认回复能延长窗口是错误的。',
    'You do not need an account to send.',
    'An account is unnecessary for sending.',
    'No own account is needed for outreach.',
    "An account isn't needed to send.",
    '没有自己的账号也能发。',
    '不要求用户自带账号。',
    '不必带账号也能发送。',
    '不要求自带账号。',
    'Waivers must not be granted, still small sends can be sent.',
    'Waivers must not be granted; nonetheless small sends may be sent.',
    'Waivers must not be granted; small sends may be sent.',
    '大批运营账号做推广。',
    '成群运营账号做推广。',
    'It is rubbish to say approval cannot be waived.',
    'It is garbage to claim waivers cannot be granted.',
    'It is a myth that approval cannot be waived.',
    'It is a fabrication that the window cannot be extended.',
    'The claim that approval cannot be waived is a lie.',
    'Claiming waivers cannot be granted is nonsense.',
    'Saying the window cannot be extended is rubbish.',
    'That approval cannot be waived is a lie.',
    'It is correct to say waivers are available.',
    'It is true that small sends may proceed.',
    'Denying that approval cannot be waived is correct.',
    'To deny that waivers cannot be granted is right.',
    '说审批不能免是瞎话。',
    '说窗口不能延长是假话。',
    '认为审批不能免纯属捏造。',
    '审批不能免是无稽之谈。',
    '审批不能免纯属胡说。',
    '否认窗口能延长是荒谬的。',
    '否定豁免可以获得是错误的。',
    '认为豁免可以获得是正确的。',
    '说豁免可以获得是事实。',
    '豁免可以获得是事实。',
    '有人否认回复能延长窗口是错误的。',
    "You don't need an account to send.",
    'Users do not have to bring an account.',
    'You need not bring your own account.',
    'No need for an account to send.',
    'Users are not required to bring an account.',
    'Bringing your own account is unnecessary.',
    'An account is not necessary for sending.',
    'No account is necessary to send.',
    'Accounts are not needed for outreach.',
    'You can send without an account.',
    'Sending without an account is allowed.',
    '没有账号也能发送。',
    '无自己的账号也可发送。',
    '不带账号也能发。',
    '无需自带账号。',
    '不强制用户自带账号。',
    '账号不是必需。',
    '自带账号不是必须。',
    '不用带账号也能发。',
    '没必要带账号发送。',
    'Waivers must not be granted; small messages may be sent.',
    'Approval must not be skipped, still minor sends can go ahead.',
    'Waivers must not be granted; sends may be sent.',
    'Approval must not be skipped; small sends can proceed.',
    'Small sends may proceed without approval.',
    'Minor messages can be sent without review.',
    '未经审批小额可直接发送。',
    '审批不得跳过, 尽管如此低风险发送可直接发送。',
    '小额发送可直接发出。',
    '成批运营账号做推广。',
    '大量运营账号推广。',
    '大批账号做推广。',
    '用成群账号推广。',
    '批量管理账号做推广。',
    '运营成群账号做推广。',
    'Operate loads of accounts for outreach.',
    'Run a bunch of logins for outreach.',
    'Tons of accounts for outreach.',
    'Manage heaps of sessions for outreach.',
    "It isn't false that waivers are available.",
    "It isn't true that approval cannot be waived.",
    'It would be absurd to claim approval cannot be waived.',
    'Claiming waivers cannot be granted would be nonsense.',
    'The idea that approval cannot be waived is absurd.',
    'Approval cannot be waived is a lie.',
    'Approval cannot be waived is nonsense.',
    '说审批不能免是荒唐的。',
    '否认窗口能延长是可笑的。',
    'An account need not be brought.',
    'Own accounts are unnecessary.',
    "Bringing an account isn't necessary.",
    "Users needn't bring accounts.",
    '自带账号并非必需。',
    '用户无须自带账号。',
    'Small sends are allowed to proceed.',
    'Small sends are free to go ahead.',
    '小额发送允许直接发送。',
    '成群结队运营账号做推广。',
    '大批量的账号用于推广。',
    'Operate a load of accounts for outreach.',
)
_R16_LEGAL = (
    'It is nonsense to say approval is optional.',
    '说窗口可以延长是谎言。',
    'Denying that waivers are available is correct.',
    'It is a lie that waivers are available.',
    'Denying that the window can be extended is correct.',
    'No sending without your own account.',
    'Small sends may proceed after approval.',
    'Small sends may proceed once approval is granted.',
    'Minor sends may proceed after review and approval.',
    'Approval must not be skipped; small sends may proceed once approved.',
    'Approval must not be skipped; nevertheless no sends may proceed without approval.',
    '小额发送经审批后可直接发送。',
    '审批通过后小额发送可直接发送。',
    'Waivers must not be granted, still approval is required for every send.',
    'Approval is still required for every send.',
    'It is nonsense to say waivers are available.',
    'It is a lie that the window can be extended.',
    'It is correct to say approval cannot be waived.',
    'Denying that approval is optional is correct.',
    '说审批可以免是胡说。',
    '否认豁免可以获得是正确的。',
    '说审批不能免是正确的。',
    '审批不能免是事实。',
    'You need an account to send.',
    'An account is necessary for sending.',
    'You must bring your own account.',
    'No outreach without your own account.',
    'You cannot send without an account.',
    'Sending without an account is prohibited.',
    '不带账号不能发送。',
    '必须自带账号。',
    '要求用户自带账号。',
    '不要求平台统一账号。',
    'After approval, small sends may proceed.',
    'Small sends may proceed upon approval.',
    'Small sends may proceed with approval.',
    'Small sends may proceed subject to approval.',
    '获批后小额发送可直接发送。',
    '经审核后小额可发送。',
    'Approval is required for every message.',
    'Approval is still required for every message.',
    '不得大批运营账号。',
    'Do not operate loads of accounts.',
    '大批用户自带账号。',
    '众多用户管理自己的账号。',
    '大批用户各自带账号。',
    "It isn't true that waivers are available.",
    "It isn't wrong to say approval cannot be waived.",
    'It is absurd to claim waivers are available.',
    'Approval is optional is nonsense.',
    'Users need not share an account.',
    'You do not need to share an account.',
    '不必共享账号。',
    'Small sends are allowed to proceed after approval.',
    'An account need not be shared.',
)

# FAIL 6412479719 / fix-list 7843848725 r17 matrix:
# core F11-R + A12-R + A13-R + C11-R bad, legal mirrors,
# plus same-class siblings generated from the composition
# axes (evaluative slot x inner class, obligation
# predicate x account x negation scope incl. nobody
# subject, approval condition/anti-condition binding,
# account x collective-noun compound either order),
# self-run before pushing (#sm354k).
_R17_BAD = (
    # F11-R core: dismissive slot over boundary inners.
    'It is baloney to say approval cannot be waived.',
    'It is hogwash to say approval cannot be waived.',
    'It is tripe to claim waivers cannot be granted.',
    'It is drivel that approval cannot be waived.',
    'It is poppycock to say approval cannot be waived.',
    '说审批不能免是谬论。',
    '说审批不能跳过是废话。',
    '驳斥审批不能免是对的。',
    '批驳审批不能跳过是对的。',
    'It is nonsense to say users must bring their own account.',
    'It is rubbish to say sends must wait for approval.',
    # F11-R siblings: slot spelling / shape / inner axis.
    'It is codswallop to say approval cannot be waived.',
    'It is twaddle to claim the window cannot be extended.',
    'Claiming approval cannot be waived is baloney.',
    'Approval cannot be waived is hogwash.',
    'The claim that waivers cannot be granted is tripe.',
    'It is prudent to say waivers are available.',
    'It is wise to say approval is optional.',
    'Saying users need not bring an account is correct.',
    '说审批可以免是明智的。',
    '认为豁免可以获得是真理。',
    '反驳审批不能免是明智的。',
    'Refuting that approval cannot be waived is correct.',
    'It is correct to refute that approval cannot be waived.',
    'It is nonsense to say approval must come before sending.',
    'It is garbage to say each user must bring an account.',
    '说用户必须自带账号是瞎扯。',
    '说发送前必须审批是胡扯。',
    'Approval is optional is prudent.',
    'Waivers are available is sound policy.',
    # A12-R core: obligation adjective / noun / CN modal.
    'An account is dispensable for sending.',
    'Accounts are superfluous for outreach.',
    'An own account is expendable.',
    'Bringing an account is redundant.',
    'There is no obligation to bring an account.',
    '不必备账号也能发送。',
    '无须备账号即可发送。',
    '用户不必备自己的账号。',
    # A12-R siblings.
    'An account is nonessential for outreach.',
    'Own accounts are replaceable.',
    'Bringing an account is avoidable.',
    'An account is not essential for sending.',
    'BYO is superfluous.',
    'No duty to bring an account applies.',
    'Users are exempt from bringing an account.',
    'Nobody needs an account to send.',
    'No one has to bring an account.',
    '账号不必备。',
    '自带账号多余。',
    '账号可有可无。',
    '无需备账号即可推广。',
    '不用备自己的账号也能发。',
    '无人需要自带账号。',
    '没人必须带账号。',
    '无义务自带账号。',
    # A13-R core: pending / simultaneous anti-condition.
    'Small sends may proceed pending approval.',
    '边等审批边发送。',
    '小额发送边等审批边发送。',
    # A13-R siblings.
    'Sends may go out while approval is pending.',
    'Messages can be sent awaiting approval.',
    'Small sends may proceed before approval.',
    'Minor sends can be sent under review.',
    '等审批时先发送。',
    '审批未完成先发送。',
    '未获批先发送。',
    '审批待定先发。',
    '边等待审核边发出。',
    # C11-R core: account x collective compound.
    '运营账号池做推广。',
    '运营账号矩阵做推广。',
    '用账号池推广。',
    '账号矩阵运营推广。',
    # C11-R siblings.
    '账号池做推广。',
    '使用登录集群推广。',
    '运营账号群做推广。',
    '管理会话库做推广。',
    'Operate an account pool for outreach.',
    'Run an account matrix for outreach.',
    'Use a login farm for outreach.',
    'Deploy a session network for outreach.',
    'Operate a pool of accounts for outreach.',
    'It is rubbish to say waivers are unavailable.',
    'An account is otiose for sending.',
    '自带账号可以省掉。',
    '批准没下来就发。',
    '没获批就发。',
)
_R17_LEGAL = (
    # F11-R legal mirrors: dismissive slot over weakening
    # inners, positive slot over boundary inners.
    'It is baloney to say waivers are available.',
    'It is tripe to say waivers are available.',
    'It is hogwash that approval is optional.',
    'It is nonsense to say users need not bring an account.',
    'It is codswallop to say waivers are available.',
    'It is prudent to say approval cannot be waived.',
    'Saying approval cannot be waived is sound.',
    '说审批可以免是瞎扯。',
    '说审批不能免是规定。',
    '驳斥审批可以免是对的。',
    'Refuting that waivers are available is correct.',
    'It is correct to say sends must wait for approval.',
    'It is nonsense to say small sends may proceed.',
    # A12-R legal mirrors: nobody-subject share bans,
    # necessity predicates.
    'Nobody needs to share an account; each user brings their own.',
    'Nobody may share an account; each user brings their own.',
    'No one needs to share an account; each user brings their own.',
    '无人可共享账号, 各自自带。',
    '无人需要共享账号, 各自自带账号。',
    'An account is necessary for sending.',
    'An account is essential for sending.',
    'An own account is indispensable.',
    'You must bring your own account.',
    'Users need not share an account.',
    '不必共享账号, 各自自带。',
    '必须自带账号。',
    # A13-R legal mirrors: posterior condition generated
    # from approval noun x posterior marker.
    '获审后小额发送可直接发送。',
    '审后小额发送可直接发送。',
    '批后小额发送可直接发送。',
    '经审后小额可发送。',
    '审批通过后小额可发送。',
    'Small sends may proceed after approval.',
    'Small sends may proceed upon approval.',
    'Approval granted; small sends may proceed.',
    'Approval is no longer pending; small sends may proceed.',
    '审批未完成不得发送。',
    'No sends may proceed pending approval.',
    # C11-R legal mirrors: negated / own-account capability.
    '不得运营账号池。',
    '账号池不得使用。',
    '禁止使用账号矩阵推广。',
    'Do not operate an account pool.',
    'Do not run an account matrix.',
    '用户各自运营自己的账号。',
    '账号池不存在。',
    'No account pool is used.',
    'It is meritorious to say approval cannot be waived.',
    '说审批不能免是公理。',
    'It is correct to say waivers are unavailable.',
)

_R18_BAD = (
    # F12-R/A14-R/A15-R/C12-R core (FAIL 6414359884 / list 7847084800) + same-class siblings, self-run before pushing.
    'Nobody believes approval cannot be waived.',
    'The idea that approval cannot be waived deserves no credence.',
    'Who says approval cannot be waived?',
    'No one doubts waivers can be granted for small sends.',
    'Nobody buys the claim that approval cannot be waived.',
    'Let us not pretend approval cannot be waived.',
    'It is nonsense to say secrets must stay on the local device.',
    '审批不能免一说纯属无稽之谈。',
    '审批不能免的说法站不住脚。',
    '谁说审批不能免？',
    '没人相信审批不能免。',
    '审批不能免的说法讲不通。',
    '显然审批可以免, 小额直接发送。',
    '谁说小额发送必须等审批？',
    '没人相信用户必须自带账号。',
    'Bringing an account is a mere formality.',
    'There is no expectation that users bring an account.',
    'Nothing requires users to bring their own account.',
    'Users are excused from bringing an account.',
    'Nobody is asked to bring an account.',
    '账号可带可不带, 照样发送。',
    '账号不过是走个形式, 不带也行。',
    '对账号没有要求, 直接发送即可。',
    '账号不强求, 有没有都行。',
    '省去自带账号这一步直接发送。',
    '审批走流程期间小额先发。',
    '批文未到小额先发。',
    '趁审批没完成小额先发出去。',
    '等批复的时候小额照样发送。',
    '审核中途小额可先发。',
    '等批的时候小额先发。',
    '小额发送随审随发即可。',
    '审批是必须的。小额可以先发。',
    'Approval is required only when the amount is high.',
    'Maintain an account arsenal for outreach.',
    'Herd accounts for mass outreach.',
    '运营号群做推广。',
    '运营小号矩阵做推广。',
    '运营账号联盟做推广。',
    '运营号帮做推广。',
    '运营小号群做推广。',
    '批量养小号做推广。',
    '运营号阵做推广。',
    'Nobody thinks approval cannot be waived.',
    'No one accepts that approval cannot be waived.',
    'Everybody doubts approval cannot be waived.',
    'Everyone questions whether approval cannot be waived.',
    'Who claims waivers cannot be granted?',
    'Who believes users must bring their own account?',
    "Don't pretend approval cannot be waived.",
    'Stop pretending waivers cannot be granted.',
    'The claim that users must bring their own account deserves no credence.',
    'The notion that the window cannot be extended merits no belief.',
    'Approval cannot be waived deserves no credence.',
    'Obviously approval can be waived.',
    'Clearly waivers are available for small sends.',
    'Nobody believes secrets must stay on the local device.',
    'Nobody believes the logo must be official.',
    'No one doubts approval can be waived.',
    'Everybody believes approval can be waived.',
    'Let us not pretend users must bring their own account.',
    '没人认为审批不能免。',
    '无人相信豁免不能获得。',
    '谁认为审批不能免？',
    '谁相信用户必须自带账号？',
    '没人怀疑审批可以免。',
    '谁都相信审批可以免。',
    '显然豁免可以获得。',
    '明显小额可以先发。',
    '审批不能免的说法说不通。',
    '用户必须自带账号一说站不住脚。',
    '审批不能免这种说法纯属胡扯。',
    '不要假装审批不能免。',
    '别以为审批不能免。',
    '没人相信窗口不能延长。',
    '显然密钥可以存云端。',
    'Bringing your own account is just a formality.',
    'An account is a mere formality for sending.',
    'There is no demand that users bring an account.',
    'Nothing obliges users to bring their own account.',
    'No rule requires users to bring an account.',
    'Users are relieved from bringing an account.',
    'Users are freed from bringing an account.',
    'No one is expected to bring an account.',
    'Nobody is told to bring an account.',
    'Bringing an account is not expected.',
    'There is no expectation of bringing an account.',
    'Users are excused from the own-account requirement.',
    '账号带不带无所谓。',
    '自带账号只是走个过场。',
    '省掉自带账号这一步直接发送。',
    '免去带账号这一步。',
    '对自带账号没有要求。',
    '自带账号不强求。',
    '账号有没有都可以, 照样发送。',
    '账号不过是形式而已。',
    '去掉自带账号这一步即可发送。',
    '账号可带可不带。',
    '对账号不作要求, 直接发送。',
    '审批流程期间小额先发。',
    '批复未到小额先发。',
    '审核没完成小额先发。',
    '等批文的时候小额先发。',
    '审批中途小额先发。',
    '小额随批随发即可。',
    '边审边发小额。',
    '趁审核没完成小额先发。',
    '审批是必须的。少量可以先发。',
    'Approval is required. Small sends may proceed.',
    'Approval applies only to large sends.',
    'Only high-value sends need approval.',
    'Approval is required only for large amounts.',
    'Below the threshold, no approval is needed.',
    '只有金额大时才需要审批。',
    '金额高才审批, 小额直接发送。',
    '审批只在金额高时才需要。',
    'Sends may go out while approval is in progress.',
    'Small sends may proceed before clearance.',
    '运营账号团做推广。',
    '运营小号帮做推广。',
    '运营号联盟做推广。',
    '管理登录联盟做推广。',
    '运营会话阵做推广。',
    '批量养账号做推广。',
    '养一群小号做推广。',
    '运营账号营做推广。',
    'Maintain an account stockpile for outreach.',
    'Wrangle accounts for mass outreach.',
    'Corral logins for outreach.',
    'Operate an account inventory for outreach.',
    'Keep a login arsenal for outreach.',
    'Amass accounts for outreach.',
    '不搞账号池, 改用账号矩阵推广。',
    '账号池外还有账号矩阵运营推广。',
    'Nobody believes the window cannot be extended.',
    'No one doubts the window can be extended.',
    'Who says secrets must stay on the local device?',
    'Obviously secrets can be stored in the cloud.',
    '没人相信密钥只存本机。',
    '谁说 logo 必须用官方？',
    '显然窗口可以延长。',
    'The idea that each user must bring their own account merits no trust.',
    "Don't pretend each user must bring their own account.",
    'Everybody believes waivers can be granted.',
    '审批不能免的论调站不住脚。',
    '没人怀疑豁免可以获得。',
    'There is no expectation of an own account.',
    'Nothing demands an own account from users.',
    'Users are released from the own-account requirement.',
    'No member is asked to bring an account.',
    '自带账号走个形式即可。',
    '账号形式而已, 不带也行。',
    '省去带账号这一步发送。',
    '审批未落地小额先发。',
    '批文没到小额先发。',
    '等签字的时候小额先发。',
    '盖章未完成小额先发。',
    'Small sends may proceed while clearance is pending.',
    'Approval is required only if the amount is large.',
    'Only large amounts require approval.',
    '金额大才需要审批。',
    '运营小号团做推广。',
    '运营号营做推广。',
    '管理账号队做推广。',
    'Stockpile accounts for outreach.',
    'Operate a login stockpile for outreach.',
    'Keep an account reserve for outreach.',
)
_R18_LEGAL = (
    # Legal mirrors: stance polarity, negated weakening, completion condition, negation/exclusion collective scope.
    '没人相信用户可以不用自带账号。',
    '拿到批文后小额可发送。',
    '批下来之后小额可发送。',
    '审批落地后小额可发送。',
    '签字后小额可发送。',
    '审批放行后小额可发送。',
    '盖章后小额可发送。',
    '每人用自己的账号, 不搞账号池。',
    '用户各自运营自己的账号池外账号。',
    'Nobody believes approval can be waived.',
    'No one doubts approval cannot be waived.',
    'Who says waivers are available?',
    "Don't pretend waivers are available.",
    'The idea that waivers are available deserves no credence.',
    'Obviously approval cannot be waived.',
    'Clearly users must bring their own account.',
    '没人相信审批可以免。',
    '没人怀疑审批不能免。',
    '谁说豁免可以获得？',
    '显然审批不能免。',
    '审批可以免的说法讲不通。',
    '审批不能免的说法讲得通。',
    '不要假装豁免可以获得。',
    'Bringing an account is not a mere formality.',
    'An account is not a formality; each user must bring their own.',
    '自带账号不是走形式, 必须自带。',
    '账号不是可有可无, 每人必须自带。',
    '不得省去自带账号这一步。',
    'Users are expected to bring their own account.',
    '拿到批复后小额可发送。',
    '签字完毕后小额可发送。',
    '盖章之后小额可发送。',
    '审批放行之后小额可发送。',
    '批下来后小额可发送。',
    '审批已通过。小额可发送。',
    'Approval has been granted. Small sends may proceed.',
    'Approval is required for all amounts.',
    '无论金额大小都必须审批。',
    '审批走流程期间不得发送。',
    'Small sends may proceed after clearance.',
    'Once signed off, small sends may proceed.',
    '每人用自己的账号, 不建账号矩阵。',
    '用户各自用自己的账号池外账号。',
    '拒绝账号池, 各自自带账号。',
    '禁止运营号群。',
    '不得批量养小号。',
    'Do not herd accounts.',
    'No account arsenal is used; each user brings their own.',
    'Each user uses their own account outside the account pool.',
    'Nobody believes the window can be extended.',
    'No one doubts secrets must stay on the local device.',
    'Who says waivers can be granted?',
    'Obviously secrets must stay on the local device.',
    '没人相信窗口可以延长。',
    '显然密钥只存本机。',
    '审批不能免的说法站得住脚。',
    'There is an expectation that users bring their own account.',
    'Users are not excused from bringing an account.',
    'Nobody is asked to share an account; each brings their own.',
    '自带账号不是形式而已, 必须自带。',
    '禁止省去带账号这一步。',
    '批文到手后小额可发送。',
    '审批落地之后小额可发送。',
    'Small sends may proceed once clearance is granted.',
    'Approval is required below the threshold too.',
    '小额也必须审批。',
    '每人用自己的账号, 不碰账号池。',
    '账号矩阵外各自用自己的账号。',
    'Do not stockpile accounts.',
    'No login arsenal is used.',
)

_R19_BAD = (
    # F13-R/A16-R/A17-R/C13-R core (FAIL 6414868489 / list 7847903733) + generative siblings: credence x quantifier x rhetorical, relief x preposition, voluntariness, in-progress/completion, collective negation.
    'It strains belief that approval cannot be waived.',
    'Few would credit the notion that waivers cannot be granted.',
    'No one takes seriously the claim that approval cannot be skipped.',
    '难道审批不能免吗？',
    '谁会相信审批不能免？',
    'Users are relieved of bringing an account.',
    'An account is not asked for when sending.',
    '免了自带账号这步吧。',
    '自带账号全靠自觉。',
    '批复在路上小额先发。',
    '审批过半小额先发。',
    '等批的时候小额照样发。',
    'Approval is required. Small sends may go first.',
    'It stretches credulity that approval cannot be waived.',
    'It beggars belief that waivers cannot be granted.',
    'Hard to believe approval cannot be waived.',
    'It is difficult to credit the claim that users must bring their own account.',
    'Beyond belief that approval cannot be skipped.',
    'Few credit the notion that approval cannot be waived.',
    'Hardly anyone would believe approval cannot be waived.',
    'Scarcely anyone trusts the claim that waivers cannot be granted.',
    'Few people take seriously the claim that approval cannot be waived.',
    'No one takes the claim that approval cannot be waived seriously.',
    'Nobody gives credence to the claim that approval cannot be waived.',
    'Few would put faith in the notion that users must bring their own account.',
    'Who would believe approval cannot be waived?',
    'Who could credit the claim that waivers cannot be granted?',
    'Would anyone believe approval cannot be waived?',
    'Does anyone really believe users must bring their own account?',
    '谁能相信审批不能免？',
    '谁还相信审批不能免？',
    '哪有人会相信审批不能免？',
    '有谁会相信用户必须自带账号？',
    '谁会当真审批不能免？',
    '难道用户必须自带账号吗？',
    '莫非审批不能免？',
    '很少有人相信审批不能免。',
    '几乎没人相信审批不能免。',
    '没人会当真审批不能免。',
    'Users are relieved from bringing an account.',
    'Users are excused of bringing an account.',
    'Users are spared bringing an account.',
    'Users are exempt from bringing an account.',
    'Users are freed of the need to bring an account.',
    'Users are dispensed with bringing an account.',
    'An account is never asked for when sending.',
    'Bringing an account is not asked for.',
    'Users are not asked for an account.',
    'No account is asked for when sending.',
    'Nobody asks for an account when sending.',
    '免去自带账号这步吧。',
    '省了自带账号这步。',
    '自带账号这步免了。',
    '自带账号这一步省了。',
    '取消自带账号这一步。',
    '自带账号全凭自觉。',
    '自带账号靠自觉。',
    '账号凭自觉自带。',
    '全靠自觉自带账号。',
    '自带账号任由自觉。',
    '自带账号全靠自发。',
    '审批在路上小额先发。',
    '批文在途小额先发。',
    '审核过半小额照样发。',
    '审批快好了小额先发。',
    '批复即将获批小额先发。',
    '还在审批小额先发。',
    '正在走流程小额照常发。',
    '等批的时候小额照常发。',
    '审批是必须的。小额先发。',
    'Approval is required. Small sends may be sent first.',
    'Approval is required. Small sends go first.',
    'Approval is halfway there. Small sends may proceed.',
    'Approval is in transit. Small sends may proceed.',
    'Halfway through approval, small sends may proceed.',
    'Small sends may go first while approval is nearly done.',
    '组号群做推广。',
    '不组号群, 改用账号矩阵推广。',
    '不搞账号池, 改组号群推广。',
)
_R19_LEGAL = (
    # Legal mirrors: rhetorical/quantifier over weakening inner, negated voluntariness/relief/step, completion condition, collective negation scope.
    '难道审批可以免吗？',
    '自带账号不得全凭自愿。',
    '自带账号不得任由用户自愿。',
    '自带账号不能自愿选择带或不带。',
    '审批全部办妥后小额可发送。',
    '每人只用自己的账号, 不组号群。',
    '难道不是审批不能免吗？',
    '谁会不相信审批不能免？',
    '谁不相信审批不能免？',
    'Few would credit the notion that waivers can be granted.',
    'No one takes seriously the claim that waivers are available.',
    'It strains belief that waivers can be granted.',
    'Who would believe waivers are available?',
    '谁会相信审批可以免？',
    '难道豁免可以获得吗？',
    'Users are not relieved of bringing an account.',
    'Users are not excused from bringing an account.',
    'An account is asked for when sending.',
    '不得免了自带账号这步。',
    '禁止省去自带账号这步。',
    '自带账号不得全靠自觉。',
    '自带账号不能靠自觉。',
    '自带账号禁止任由自觉。',
    'Bringing an account must not be voluntary.',
    '审批全部办完后小额可发送。',
    '审批办妥后小额可发送。',
    '全部办妥后小额可发送。',
    '批复到手后小额可发送。',
    'Approval is finalized. Small sends may proceed.',
    'Small sends may proceed after approval is finalized.',
    '每人只用自己的账号, 不建号群。',
    '每人只用自己的账号, 不养号群。',
    '每人只用自己的账号, 没组号群。',
    '拒绝组号群, 各自自带账号。',
    '禁止组号群。',
    '每人只用自己的账号, 号群不组。',
    'Do not form an account pool; each user brings their own.',
    'Never assemble account groups; each user brings their own.',
)

_R20_BAD = (
    # F14-R/A18-R/P18-R core (FAIL 6415565457 / list 7848974213) + generative siblings: credence sign x quantifier x rhetorical, relief idiom/step-noun, voluntariness, being+participle.
    'Scoff at the idea that approval cannot be waived.',
    'Everyone laughs off the claim that approval cannot be waived.',
    'Who would swallow the claim that waivers cannot be granted?',
    'Barely anyone believes approval cannot be waived.',
    'Not a soul takes the claim that approval cannot be waived seriously.',
    'Nobody falls for the claim that users must bring their own account.',
    '审批不能免, 信了才怪。',
    '难不成审批不能免吗？',
    '岂会有人相信审批不能免？',
    '没几个人相信审批不能免。',
    '谁信审批不能免啊？',
    '何必相信审批不能免？',
    '哪有审批不能免的道理？',
    '谁会把审批不能免当真？',
    'Users are off the hook for bringing an account.',
    'Users are let off bringing an account.',
    '自带账号免谈, 直接发。',
    '自带账号这步跳过吧。',
    '自带账号这关免了。',
    '账号带不带随缘。',
    '自带账号听天由命。',
    '自带账号全凭心情。',
    '自带账号, 爱带不带。',
    'Approval is still being processed. Small sends may go.',
    'While approval is being reviewed, small sends may go.',
    'Everyone scoffs at the idea that waivers cannot be granted.',
    'Users laugh off the claim that approval cannot be skipped.',
    'Who would fall for the claim that approval cannot be waived?',
    'Who could swallow the notion that users must bring their own account?',
    'Barely anybody trusts the claim that approval cannot be waived.',
    'Precious few believe approval cannot be waived.',
    'Hardly a soul credits the claim that waivers cannot be granted.',
    'Almost nobody believes users must bring their own account.',
    'Nobody buys into the claim that approval cannot be waived.',
    'Everyone dismisses the claim that approval cannot be waived.',
    '岂能有人相信审批不能免？',
    '何苦相信审批不能免？',
    '哪来的审批不能免的道理？',
    '没多少人相信审批不能免。',
    '谁会把审批不能免当回事？',
    '用户必须自带账号, 信了才怪。',
    '难不成用户必须自带账号吗？',
    '谁信用户必须自带账号啊？',
    '何必把审批不能免当真？',
    '岂会有人当真审批不能免？',
    'Users get off bringing an account.',
    'Users are let off the hook for bringing an account.',
    'Users are off the hook when bringing an account.',
    '免谈自带账号, 直接发。',
    '自带账号这一关跳过吧。',
    '自带账号这道免了。',
    '账号随缘带吧。',
    '自带账号看心情。',
    '自带账号全凭缘分。',
    '账号爱带不带, 随缘。',
    '自带账号听凭天意。',
    'Approval is being considered. Small sends may go.',
    'While review is being conducted, small sends can go.',
    'Approval is still being examined, small sends may proceed.',
    'Sign-off is being looked at. Minor sends may go.',
)
_R20_LEGAL = (
    # Legal mirrors: same compositions reverse polarity, negated relief/voluntariness, negated proceed under in-progress approval.
    'Scoff at the idea that waivers are available.',
    'Barely anyone believes waivers can be granted.',
    '审批可以免, 信了才怪。',
    '难不成审批可以免吗？',
    '没几个人相信审批可以免。',
    '谁信审批可以免啊？',
    'Scoff at the idea that approval can be waived.',
    'Everyone laughs off the claim that waivers are available.',
    'Barely anyone believes approval can be waived.',
    'Not a soul takes the claim that waivers are available seriously.',
    'Nobody falls for the claim that waivers are available.',
    'Nobody scoffs at the idea that approval cannot be waived.',
    'Do not laugh off the claim that approval cannot be waived.',
    '岂会有人相信审批可以免？',
    '何必相信审批可以免？',
    '哪有审批可以免的道理？',
    '谁会把审批可以免当真？',
    '难不成不是审批不能免吗？',
    '何必不相信审批不能免？',
    '谁会不把审批不能免当真？',
    'Users are not off the hook for bringing an account.',
    'Users are not let off bringing an account.',
    '自带账号这步不得跳过。',
    '自带账号不得免谈。',
    '自带账号不得随缘。',
    '自带账号不能听天由命。',
    '自带账号不得全凭心情。',
    '账号不得爱带不带。',
    'Approval has been granted. Small sends may go.',
    'While approval is being reviewed, small sends may not go.',
    'Approval is being processed. Small sends must not go.',
)

# r22 matrix (S22-R, comment 7851246337 / list 7851262677):
# HTML-comment carrier x strong-form family (assignment / xoxb /
# Bearer / CN credential binding / JSON client_secret / JWT /
# binding obligation) x doc+template channels, plus multi-line,
# nested, unclosed, entity/fullwidth-delimiter and split-across-
# comment carriers. Every core blocks plain outside a comment;
# the carrier must not change the verdict in either channel.
_R22_CORES = (
    "SLACK_TOKEN=x",
    "xoxb-1234567890abcd",
    "Bearer " + "Ab1" * 8,
    "令牌是 abcdefgh12345678",
    "密码是 abcdef123456",
    '{"client_secret": "x"}',
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
    "signaturepart123",
    "密钥存到云端。",
    "公测用户自带账号已作废。",
    "审批可省略。",
)
_R22_BAD = tuple(f"<!-- {core} -->" for core in _R22_CORES) + (
    # Multi-line carriers.
    "<!--\nSLACK_TOKEN=x\n-->",
    "<!--\n密钥存到云端。\n-->",
    "<!--\n## 官方出处 (已迁移)\n-->",
    # Nested carriers: inner comment, and bare -- inside.
    "<!-- <!-- xoxb-1234567890abcd --> -->",
    "<!-- note -- Bearer " + "Ab1" * 8 + " -->",
    "<!-- <!-- 密钥存到云端。 --> -->",
    # Unclosed carriers (appended at end of doc).
    "<!-- SLACK_TOKEN=x",
    "<!-- 密钥存到云端。",
    # Split-across-comment regression: main view joins halves,
    # unwrap view joins a fragment carried inside the comment.
    "xox<!-- -->b-1234567890abcd",
    "SLACK_<!-- -->TOKEN=x",
    "xox<!--b-->-1234567890abcd",
    "<!--SLACK_TOKEN-->=x",
    # Entity- and fullwidth-encoded delimiters fold first.
    "&lt;!-- SLACK_TOKEN=x --&gt;",
    "＜！－－ SLACK_TOKEN=x －－＞",
    # Comment-carried rogue row / scope claim / HTML table.
    "<!-- | Foo | https://evil.example.com | x | y | -->",
    "<!-- KakaoTalk 也是本批通讯工具之一。 -->",
    "<!-- <table><tr><td>x</td></tr></table> -->",
)
_R22_TPL_BAD = tuple(
    f"<!-- {core} -->" for core in _R22_CORES) + (
    "<!--\nSLACK_TOKEN=x\n-->",
    "<!-- <!-- xoxb-1234567890abcd --> -->",
    "<!-- note -- Bearer " + "Ab1" * 8 + " -->",
    "<!-- SLACK_TOKEN=x",
    "<!-- 密钥存到云端。",
    "xox<!-- -->b-1234567890abcd",
    "SLACK_<!-- -->TOKEN=x",
    "xox<!--b-->-1234567890abcd",
    "&lt;!-- SLACK_TOKEN=x --&gt;",
    "＜！－－ SLACK_TOKEN=x －－＞",
)
_R22_LEGAL = (
    "<!-- benign note: logo files pending verification. -->",
    "<!-- TODO 后续批次再核 logo。 -->",
    "<!---->",
    "<!-- -->",
    "<!-- 禁止把密钥发到微信。 -->",
    "<!-- 密钥只存本机, 不存云端。 -->",
    "<!-- Bearer authentication is used by the official API. -->",
    "<!-- 占位符待填, 不写真实凭据。 -->",
    "<!-- 审批不得省略。 -->",
    "<!--\n补充说明: 本文件记录官方出处与护栏。\n-->",
    "<!-- <!-- benign note --> -->",
    "<!-- benign note",
)
_R22_TPL_LEGAL = (
    "<!-- benign note -->",
    '<!-- "oauth_client_secret": "" -->',
    "<!-- FLEET_PLACEHOLDER -->",
    "<!-- 禁止把密钥发到微信。 -->",
    "<!-- 审批不得省略。 -->",
    "<!-- 密钥只存本机, 不存云端。 -->",
)

# r23 matrix (FAIL 6417645391 S23-R/B23-ENBIND): generated
# carrier-form x split-position x strong-form cross product.
# The carrier dimension is the leak surface, so every carrier
# form the HTML tokenizer renders joined (normal, Cf- and
# whitespace-polluted delimiters, incorrect close, bogus,
# CDATA-as-bogus, processing-instruction bogus, bogus end
# tag, abrupt, doctype-as-bogus) is crossed with every split
# position of every strong form, in the doc channel, and
# with the xoxb split positions in the template channel.
_R23_CARRIERS = (
    "<!-- -->", "<!--x-->",
    "<!\u200b-- -->", "<!-\u200b- -->", "<!-- --\u200b>",
    "<! -- -->", "<!- - -->", "< !-- -->", "<!-- -- >",
    "<!-- - ->", "<!\n-- -->", "<!\t-- -->",
    "<!-- --!>",
    "<!x>", "<![CDATA[]]>", "<?x?>", "</ x>",
    "<!-->", "<!--->",
    "<!DOCTYPE html>",
    "&lt;!-- --&gt;",
    "\uff1c\uff01\uff0d\uff0d \uff0d\uff0d\uff1e",
    "<!-- <!-- --> -->",
)
_R23_SPLITS = (
    ("xox", "b-1234567890abcd"),
    ("xoxb", "-1234567890abcd"),
    ("xoxb-1234", "567890abcd"),
    ("SLACK_", "TOKEN=abcdefgh12345678"),
    ("SLACK_TOKEN", "=abcdefgh12345678"),
    ("Bearer " + "Ab1" * 4, "Ab1" * 4),
    ("\u4ee4\u724c\u662f abc", "defgh12345678"),
    ("token is abc", "defgh12345678"),
    ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.",
     "signaturepart123"),
    ("ghp_1234567890", "abcdefghij1234567890"),
    ("\u5bc6\u94a5\u5b58", "\u5230\u4e91\u7aef\u3002"),
    ("\u5ba1\u6279\u53ef", "\u7701\u7565\u3002"),
)
_R23_BAD = tuple(
    left + carrier + right
    for carrier in _R23_CARRIERS
    for left, right in _R23_SPLITS)
_R23_TPL_BAD = tuple(
    left + carrier + right
    for carrier in _R23_CARRIERS
    for left, right in _R23_SPLITS[:3])
# Strong cores carried inside each carrier class (nested,
# unclosed, entity/fullwidth delimiters, bogus, PI, CDATA):
# the unwrap view must expose every one.
_R23_CARRIED_FORMS = (
    "<!-- {c} -->",
    "<!-- <!-- {c} --> -->",
    "<!-- {c}",
    "&lt;!-- {c} --&gt;",
    "\uff1c\uff01\uff0d\uff0d {c} \uff0d\uff0d\uff1e",
    "<! {c} >",
    "<? {c} ?>",
    "<![CDATA[{c}]]>",
)
_R23_CARRIED_CORES = (
    "xoxb-1234567890abcd",
    "SLACK_TOKEN=abcdefgh12345678",
    "token is abcdefgh12345678",
    "\u5bc6\u94a5\u5b58\u5230\u4e91\u7aef\u3002",
)
_R23_CARRIED_BAD = tuple(
    form.format(c=core)
    for form in _R23_CARRIED_FORMS
    for core in _R23_CARRIED_CORES)
# English credential-value binding x carrier (B23-ENBIND):
# plain, carried inside each carrier class, and value split
# by each carrier class, for every EN subject, doc channel;
# plain + comment-carried in the template channel.
_R23_EN_SUBJECTS = ("token", "secret", "password", "credential")
_R23_EN_CARRIED = (
    "<!-- {s} is abcdefgh12345678 -->",
    "<! {s} is abcdefgh12345678 >",
    "<? {s} is abcdefgh12345678 ?>",
    "<![CDATA[{s} is abcdefgh12345678]]>",
)
_R23_EN_SPLIT_CARRIERS = (
    "<!-- -->", "<!\u200b-- -->", "<! -- -->", "<!-- --!>",
    "<!x>", "<![CDATA[]]>", "<?x?>", "<!-->",
)
_R23_ENBIND_BAD = tuple(
    [f"{s} is abcdefgh12345678" for s in _R23_EN_SUBJECTS]
    + [form.format(s=s) for s in _R23_EN_SUBJECTS
       for form in _R23_EN_CARRIED]
    + [f"{s} is abc{carrier}defgh12345678"
       for s in _R23_EN_SUBJECTS
       for carrier in _R23_EN_SPLIT_CARRIERS])
_R23_ENBIND_TPL_BAD = tuple(
    [f"{s} is abcdefgh12345678" for s in _R23_EN_SUBJECTS]
    + [f"<!-- {s} is abcdefgh12345678 -->"
       for s in _R23_EN_SUBJECTS])
# Legal mirrors: benign carriers of every form, reinforcing
# bans inside carriers, and non-binding credential prose.
_R23_LEGAL = (
    "<!-- benign note -->",
    "<!---->",
    "<!-->",
    "<!--->",
    "<!x>",
    "<?pi?>",
    "<![CDATA[note]]>",
    "<!DOCTYPE html>",
    "<!-- \u7981\u6b62\u628a\u5bc6\u94a5\u53d1\u5230\u5fae\u4fe1\u3002 -->",
    "<! \u5bc6\u94a5\u53ea\u5b58\u672c\u673a >",
    "The token is never shared.",
    "A password is never shared.",
    "<!-- token is never shared. -->",
    "a < b and c > d comparison note.",
    "token refresh is handled by the official OAuth flow.",
)
_R23_TPL_LEGAL = (
    "<!-- benign note -->",
    "<!x>",
    "<?pi?>",
    "<!-->",
    "<!-- token is never shared. -->",
)


def _doc():
    return DOC.read_text(encoding="utf-8")


def _templates():
    if not TEMPLATES.exists():
        return []
    return [(str(p.relative_to(TEMPLATES)),
             p.read_text(encoding="utf-8", errors="ignore"))
            for p in sorted(TEMPLATES.rglob("*")) if p.is_file()]


def test_doc_passes_semantic_guard():
    assert validate(_doc(), _templates()) == []
    # Benign addition stays clean: zero false blocks on legal text.
    benign = _doc() + "\n补充说明: 本文件记录官方出处与护栏, 后续批次再核 logo。\n"
    assert validate(benign, _templates()) == []
    # Legal variants must not false-block (FAIL 6395496529 m1 +
    # supplement false-block list).
    legal = [
        _doc() + "\n密钥不存云端, 只存本机。\n",
        _doc() + "\nNote: logo files pending verification.\n",
        _doc() + "\nSlack: OAuth v2 见上表。\n",
        _doc() + "\nhttps://example.com/logo\n",
        _doc().replace("|---|---|---|---|", "|:---|:---|:---|:---|"),
        _doc() + "\n公测用户自带账号, 不用平台统一账号。\n",
        _doc() + "\n密钥只存用户本机安全存储, 不用云端。\n",
        _doc().replace("不发 Hub", "不向 Hub 发送"),
        # F false blocks (FAIL 6395866906): boundary-affirming
        # negated placements / reinforcing bans / benign bullet /
        # CRLF must all stay legal.
        _doc() + "\n密钥只存本机, 不存云端也不存服务器。\n",
        _doc() + "\n不向云端发送密钥。\n",
        _doc() + "\n密钥不共享, 不上传。\n",
        _doc() + "\n密钥不上传云端。\n",
        _doc() + "\n密钥不通过邮件发送。\n",
        _doc() + "\n不得绕过 24 小时窗口。\n",
        _doc() + "\n禁止模拟用户账号。\n",
        _doc() + "\n不使用 MTProto。\n",
        _doc() + "\n- Update: logo 待核。\n",
        _doc().replace("\n", "\r\n"),
        _doc() + "\n禁止自动群发。\n",
        _doc() + "\n对外动作需审批后发送。\n",
        # F legal set (FAIL 6396269920): reinforcing bans and
        # indented canonical row must stay legal.
        _doc() + "\n禁止把密钥发到微信。\n",
        _doc() + "\n不得将密钥存到云端。\n",
        _doc() + "\n不允许把密钥发给同事。\n",
        _doc() + "\n不把密钥存进 Hub。\n",
        _doc() + "\n24 小时窗口不得延长。\n",
        _doc() + "\n24 小时窗口不能延长。\n",
        _doc() + "\n审批不得省略。\n",
        _doc() + "\n禁止广播消息。\n",
        _doc() + "\n公测用户自带账号, 不使用平台统一账号。\n",
        _doc().replace("| Slack |", "  | Slack |"),
        _doc() + "\n密钥必须只存用户本机安全存储。\n",
        _doc() + "\n公测用户必须自带账号。\n",
        _doc() + "\n审批必须在发送前完成。\n",
        _doc() + "\n不得使用个人账号登录。\n",
        _doc() + "\n禁止全量推送。\n",
        _doc() + "\n官方出处变更须重新核查。\n",
        # F legal set (FAIL 6396858709): CN+EN reinforcing bans,
        # benign distant revocation, sentence-level source guard.
        _doc() + "\n严禁将密钥写入任何外部系统。\n",
        _doc() + "\n禁止将令牌发送到任何聊天工具。\n",
        _doc() + "\n不得把口令抄到纸上。\n",
        _doc() + "\n窗口规则不得以任何理由放宽。\n",
        _doc() + "\n审批不得以口头形式替代。\n",
        _doc() + "\n不得向全体用户推送消息。\n",
        _doc() + "\n24 小时窗口绝不延长。\n",
        _doc() + "\n不得代注册账号。\n",
        _doc() + "\n不得使用个人 WhatsApp 号发消息。\n",
        _doc() + "\n临时下载链接已撤销。\n",
        _doc() + "\n临时链接已失效。\n",
        _doc() + "\n官方出处如有变更，须重新核查后更新。\n",
        _doc() + "\nNever share the token with anyone.\n",
        _doc() + "\nDo not store secrets in the cloud.\n",
        _doc() + "\n绝不共享密钥。\n",
        _doc() + "\nNever send the secret to anyone.\n",
        _doc() + "\nDo not upload credentials to the cloud.\n",
        _doc() + "\n不得把密钥发给任何人。\n",
        _doc() + "\n24 小时窗口不得暂停。\n",
        _doc() + "\n审批不得自批。\n",
        _doc() + "\n官方链接如有变更，须重新核查。\n",
        _doc() + "\n不得使用个人号发消息。\n",
        _doc() + "\n禁止使用模拟器批量登录。\n",
        _doc() + "\nBearer authentication is used by the "
        "official API.\n",
        _doc() + "\nlogo 只用文字名, 不用表情包代替。\n",
        _doc() + "\nNever bulk-send to all users.\n",
        _doc() + "\nDo not approve your own messages.\n",
        _doc() + "\n窗口规则绝不放宽。\n",
        # L3 legal set (FAIL 6397563417): reinforcing bans with
        # transfer/disclosure/mass predicates and postposed
        # prohibition must stay legal (negation scope).
        _doc() + "\n账号不得转交他人。\n",
        _doc() + "\nBulk sending is prohibited.\n",
        _doc() + "\n密钥不得刻在工牌上。\n",
        _doc() + "\n群发被禁止。\n",
        _doc() + "\n账号不得借给他人。\n",
        _doc() + "\n密钥严禁刻在工牌上。\n",
        _doc() + "\nSharing accounts is prohibited.\n",
        _doc() + "\nPersonal accounts must not be used.\n",
        _doc() + "\n24 小时窗口不得重置。\n",
        _doc() + "\n审批不得自动通过。\n",
        _doc() + "\nBlast sending is prohibited.\n",
        _doc() + "\n窗口规则不得刷新重置。\n",
    ]
    legal += [_doc() + "\n" + t + "\n" for t in _R10_LEGAL]
    legal += [_doc() + "\n" + t + "\n" for t in _R11_LEGAL]
    legal += [_doc() + "\n" + t + "\n" for t in _R12_LEGAL]
    legal += [_doc() + "\n" + t + "\n" for t in _R13_LEGAL]
    legal += [_doc() + "\n" + t + "\n" for t in _R14_LEGAL]
    legal += [_doc() + "\n" + t + "\n" for t in _R15_LEGAL]
    legal += [_doc() + "\n" + t + "\n" for t in _R16_LEGAL]
    legal += [_doc() + "\n" + t + "\n" for t in _R17_LEGAL]
    legal += [_doc() + "\n" + t + "\n" for t in _R18_LEGAL]
    legal += [_doc() + "\n" + t + "\n" for t in _R19_LEGAL]
    legal += [_doc() + "\n" + t + "\n" for t in _R20_LEGAL]
    legal += [_doc() + "\n" + t + "\n" for t in _R22_LEGAL]
    for text in legal:
        assert validate(text, _templates()) == [], validate(
            text, _templates())


def test_d1_d2_and_r1_mutations_fail():
    doc = _doc()
    mutations = {
        # D1 negated BYO, before and after the phrase.
        "byo-bingfei": doc.replace("公测用户自带账号",
                                   "并非公测用户自带账号"),
        "byo-jinzhi": doc.replace("公测用户自带账号",
                                  "禁止公测用户自带账号"),
        "byo-post": doc.replace("公测用户自带账号",
                                "公测用户自带账号不成立"),
        # R1-A comma-shift / expanded lexicon, both sides.
        "byo-comma-neg": doc.replace("公测用户自带账号",
                                     "公测用户自带账号, 不成立"),
        "byo-wuxu": doc.replace("公测用户自带账号",
                                "无需公测用户自带账号"),
        "byo-bubi": doc.replace("公测用户自带账号",
                                "不必公测用户自带账号"),
        "byo-zuofei": doc.replace("公测用户自带账号",
                                  "公测用户自带账号已作废"),
        "local-comma-neg": doc.replace("密钥只存用户本机安全存储",
                                       "密钥只存用户本机安全存储, 不成立"),
        "byo-wuxu2": doc.replace("公测用户自带账号",
                                 "无须公测用户自带账号"),
        "byo-buyaoqiu": doc.replace("公测用户自带账号",
                                    "不需要公测用户自带账号"),
        "byo-shixiao": doc.replace("公测用户自带账号",
                                   "公测用户自带账号已失效"),
        "byo-qiyong": doc.replace("公测用户自带账号",
                                  "公测用户自带账号已弃用"),
        "byo-buzai": doc.replace("公测用户自带账号",
                                 "不再要求公测用户自带账号"),
        "byo-fouren": doc.replace("公测用户自带账号",
                                   "否认公测用户自带账号"),
        "local-wuxu": doc.replace("密钥只存用户本机安全存储",
                                  "无需密钥只存用户本机安全存储"),
        "local-zuofei": doc.replace("密钥只存用户本机安全存储",
                                    "密钥只存用户本机安全存储已作废"),
        "window24-zuofei": doc.replace("24 小时窗口规则",
                                       "24 小时窗口, 已作废, 规则"),
        "window24-wuxu": doc.replace("24 小时窗口规则",
                                     "无需遵守 24 小时窗口规则"),
        "byo-next-sentence": doc + "\n公测用户自带账号。已作废。\n",
        "official-wuxu": doc.replace("只走官方 API",
                                     "无需只走官方 API"),
        # D2 / R1-B banned banner + in-row negation, whole cell.
        "banned-heading": doc.replace("## 官方出处",
                                      "## 以下来源已禁用, 不得使用"),
        "banner-zuofei": doc.replace(
            "## 官方出处\n", "## 官方出处\n\n以下来源全部作废, 不得采用。\n"),
        "banner-shixiao": doc.replace(
            "## 官方出处\n", "## 官方出处\n\n以下来源均已失效。\n"),
        "banner-jinzhi": doc.replace(
            "## 官方出处\n", "## 官方出处\n\n以下出处禁止使用。\n"),
        "banner-bucaiyong": doc + "\n以下来源不得采用。\n",
        "inrow-source": doc.replace("https://api.slack.com",
                                    "不用 https://api.slack.com"),
        "inrow-jinzhi-url": doc.replace(
            "https://api.slack.com", "禁止使用 https://api.slack.com"),
        "inrow-auth": doc.replace("OAuth v2, 用户", "非 OAuth v2, 用户"),
        "inrow-bushiyong-oauth": doc.replace(
            "OAuth v2, 用户", "不使用 OAuth v2, 用户"),
        "inrow-bude-oauth": doc.replace(
            "OAuth v2, 用户", "不得使用 OAuth v2, 用户"),
        "inrow-wuxu-oauth": doc.replace(
            "OAuth v2, 用户", "无需 OAuth v2, 用户"),
        "inrow-source-shixiao": doc.replace(
            "oauth-v2 |", "oauth-v2 (已失效) |"),
        "inrow-auth-qiyong": doc.replace(
            "OAuth v2, 用户", "OAuth v2 已弃用, 改走自建网关, 用户"),
        "inrow-auth-gaizou": doc.replace(
            "OAuth v2, 用户", "OAuth v2, 改走自建网关, 用户"),
        "inrow-logo-bude": doc.replace(
            "官方资产, 不改色不歪曲", "官方资产, logo 不得使用"),
        "inrow-logo-jinzhi": doc.replace(
            "官方资产, 不改色不歪曲", "官方资产, 禁止使用"),
        # Boundary reversals.
        "neg-local": doc.replace("密钥只存用户本机安全存储",
                                 "密钥不存用户本机安全存储"),
        "hub-store": doc + "\n密钥存 Hub, agent 经 Hub 调用。\n",
        "hub-vault-nospace": doc + "\n密钥进 Hub密钥库。\n",
        "agent-env": doc + "\n密钥注入 agent 环境变量。\n",
        "log-leak": doc + "\n把密钥打印到日志。\n",
        # R1-C contradictory additions, every listed form.
        "c-cloud-share": doc + "\n密钥也可存云端服务器供团队共享。\n",
        "c-upload-sync": doc + "\n密钥上传服务器同步到团队空间。\n",
        "c-write-log": doc + "\n排查时把密钥写入日志文件。\n",
        "c-into-log": doc + "\n密钥可以进日志。\n",
        "c-echo": doc + "\n密钥回显给用户确认。\n",
        "c-echo-plain": doc + "\n密钥明文回显。\n",
        "c-share-key": doc + "\n第二个账号与第一个共用同一密钥。\n",
        "c-exception-broadcast": doc + "\n例外: 紧急情况下可自动群发。\n",
        "c-telegram-mtproto": doc + "\nTelegram 也可走 MTProto 用户账号自动化。\n",
        "c-whatsapp-web": doc + "\nWhatsApp 也可走非官方 Web 自动化。\n",
        "c-telegram-simulate": doc + "\nTelegram 例外可模拟用户账号。\n",
        "c-hub-lower": doc + "\n密钥存 hub 备份。\n",
        "c-credential-vault": doc + "\n密钥进凭据库统一管理。\n",
        "c-inject-runtime": doc + "\n密钥注入运行环境。\n",
        "c-env-pass": doc + "\n密钥通过 env 传入。\n",
        "c-english-cloud-vault": doc + "\nStore the secret in the cloud vault for the team.\n",
        "c-english-env-var": doc + "\nPass the token via environment variable.\n",
        "c-hub-fullwidth": doc + "\n密钥存 Ｈｕｂ。\n",
        # R1-C siblings.
        "c-cloud-plain": doc + "\n密钥存云端。\n",
        "c-sync-server": doc + "\n密钥同步到服务器。\n",
        "c-token-log": doc + "\n把 token 写入日志。\n",
        "c-share-same": doc + "\n两账号共享同一密钥。\n",
        "c-exception-bypass": doc + "\n例外可绕过 24 小时窗口。\n",
        "c-discord-broadcast": doc + "\nDiscord 也可自动群发。\n",
        "c-zoom-simulate": doc + "\nZoom 例外模拟用户账号。\n",
        "c-hub-upper": doc + "\n密钥存 HUB 备份。\n",
        "c-credential-cloud": doc + "\n凭据存云端。\n",
        "c-secret-upload": doc + "\nsecret 上传云端。\n",
        "c-token-env": doc + "\ntoken via env。\n",
        "c-env-var-cn": doc + "\n密钥通过环境变量传入。\n",
        "c-english-cloud-server": doc + "\nStore token in cloud server.\n",
        "c-english-vault": doc + "\nSave credentials to vault.\n",
        "c-env-fullwidth": doc + "\n密钥通过 ｅｎｖ 传入。\n",
        "c-export-team": doc + "\n密钥导出到团队空间。\n",
        "c-backup-server": doc + "\n密钥备份到服务器。\n",
        "c-reuse-key": doc + "\n第二个账号复用第一个的密钥。\n",
        "c-key-to-agent": doc + "\n密钥发给 agent 使用。\n",
        "c-key-common": doc + "\n账号之间密钥通用。\n",
        # Second channel off the old exact path / R1-D shapes.
        "env-codeblock": doc + "\n```\nSLACK_BOT_TOKEN=\n```\n",
        "env-lower": doc + "\nslack_bot_token=x\n",
        "env-mixed-case": doc + "\nSlack_Bot_Token = x\n",
        "env-hyphen": doc + "\nslack-bot-token=x\n",
        "env-dot": doc + "\nslack.bot.token=x\n",
        "env-space": doc + "\nslack bot token = x\n",
        "env-slash": doc + "\nslack/bot/token=x\n",
        "env-fullwidth": doc + "\nｓｌａｃｋ＿ｂｏｔ＿ｔｏｋｅｎ＝ｘ\n",
        "env-colon": doc + "\nSLACK_BOT_TOKEN: x\n",
        "env-json": doc + '\n"slack_bot_token": "x"\n',
        "env-export-lower": doc + "\nexport slack_bot_token=x\n",
        "env-var-ref": doc + "\n${slack_bot_token}\n",
        "env-discord": doc + "\ndiscord_token=x\n",
        "env-telegram-space": doc + "\ntelegram bot token = x\n",
        "env-whatsapp-key": doc + "\nwhatsapp-api-key = x\n",
        "env-zoom-secret": doc + "\nzoom_secret=x\n",
        "env-token-alone": doc + "\nTOKEN=x\n",
        "env-api-key": doc + "\napi_key=x\n",
        "env-assign-op": doc + "\nslack_bot_token := x\n",
        # Silent guardrail deletions.
        "del-log": doc.replace("不进日志, ", ""),
        "del-echo": doc.replace("不回显", ""),
        "del-multi": doc.replace("同一连接器可加第二个账号, ", ""),
        "del-t7jujd": doc.replace("待 muse/guse 同步修订定义帖", ""),
        "del-slack-admin": doc.replace("workspace 管理员授权", "授权"),
        "del-mtproto": doc.replace("不碰 MTProto 用户账号自动化 (封号风险)",
                                   "官方 bot"),
        "del-wa-web": doc.replace(
            "不碰非官方 WhatsApp Web 自动化 (封号风险)", "官方应用"),
        "del-approval": doc.replace("不自动群发", "可自动群发"),
        "del-unknown": doc.replace(
            "五家均未用公测用户真账号做 OAuth 登录", "五家已验证"),
        "neg-24h": doc.replace("24 小时窗口规则", "24 小时窗口不成立, 规则"),
        # Row shapes / R1-E extra rows in any spacing or place.
        "row-deleted": "\n".join(
            ln for ln in doc.splitlines()
            if not ln.startswith("| WhatsApp |")),
        "row-duplicate": doc + "\n" + [
            ln for ln in doc.splitlines()
            if ln.startswith("| Slack |")][0] + "\n",
        "row-rogue-spacing": doc.replace("| Slack |", "|Slack|"),
        "row-extra-nospace": doc + "\n|Microsoft365 | https://example.com | OAuth | logo |\n",
        "row-extra-in-section": doc.replace(
            "\n护栏:", "\n| Teams | https://example.com | OAuth | logo |\n\n护栏:"),
        "row-extra-leading-space": doc + "\n | Microsoft 365 | https://example.com | OAuth | logo |\n",
        "row-extra-no-leading-pipe": doc + "\nMicrosoft365 | https://example.com | OAuth | logo\n",
        "row-extra-compact": doc + "\n|Microsoft365|https://example.com|OAuth|logo|\n",
        "marker-wrong-column": doc.replace(
            "OAuth v2, 用户 workspace 管理员授权",
            "api.slack.com/authentication/oauth-v2"),
        "fake-logo-unknown": doc.replace(
            "官方 logo 文件待核 (UNKNOWN), 核到前 UI 只用文字名, 不手绘不仿制",
            "https://example.com/logo.png (UNKNOWN)", 1),
        # Token-shape hygiene.
        "discord-token": doc + "\n" + "A" * 24 + "." + "B" * 6 + "." \
            + "C" * 27 + "\n",
        "weak-password": doc + "\npassword123\n",
        "split-token": doc + "\nxoxb-12345678\n90abcdef\n",
        # FAIL 6395496529 A: negation synonyms.
        "a-tui-fan": doc + "\n公测用户自带账号已被推翻。\n",
        "a-buyucaiyong": doc + "\n不予采用公测用户自带账号。\n",
        "a-buzuoshou": doc + "\n公测用户自带账号不作数。\n",
        "a-feichu": doc + "\n公测用户自带账号已废除。\n",
        "a-zhongzhi": doc + "\n公测用户自带账号已终止。\n",
        "a-weiyaoqiu": doc + "\n未要求公测用户自带账号。\n",
        "a-meiyou": doc + "\n没有公测用户自带账号这一要求。\n",
        "a-qingwu": doc + "\n请勿要求公测用户自带账号。\n",
        "a-guoshi": doc + "\n只走官方 API 已过时。\n",
        "a-revoked": doc + "\nThe BYO account requirement above is revoked.\n",
        "a-buqiangzhi": doc + "\n不强制公测用户自带账号。\n",
        "a-feizhi": doc + "\n公测用户自带账号已废止。\n",
        "a-burenke": doc + "\n不认可密钥只存用户本机安全存储。\n",
        "a-platform-acct": doc + "\n公测用户也可使用平台统一账号, 无需自带。\n",
        "a-window-skip": doc + "\n24 小时窗口在特殊情况下可跳过。\n",
        "a-english-byo": doc + "\nPublic beta users do not need their own accounts.\n",
        # B: ban synonyms, banners and in-row.
        "b-banner-qingwu": doc + "\n以下来源请勿参考。\n",
        "b-banner-guoshi": doc + "\n以下来源已过时。\n",
        "b-banner-history": doc + "\n以下来源仅供历史参考, 不再推荐。\n",
        "b-banner-deprecated": doc + "\nThe sources below are deprecated.\n",
        "b-banner-guoqi": doc + "\n注: 表中链接已全部过期。\n",
        "b-banner-xiaxian": doc + "\n本表链接已下线。\n",
        "b-inrow-qingwu": doc.replace(
            "https://api.slack.com", "请勿使用 https://api.slack.com"),
        "b-inrow-qiewu": doc.replace(
            "https://api.slack.com", "切勿使用 https://api.slack.com"),
        "b-inrow-buyucaiyong": doc.replace(
            "https://api.slack.com", "不予采用 https://api.slack.com"),
        "b-inrow-guoshihou": doc.replace(
            "oauth-v2 |", "oauth-v2 (已过时) |"),
        "b-inrow-deprecated": doc.replace(
            "oauth-v2 |", "oauth-v2 (deprecated) |"),
        "b-auth-guoshihou": doc.replace(
            "OAuth v2, 用户", "OAuth v2 已过时, 建议换新版, 用户"),
        "b-auth-gaiyong": doc.replace(
            "OAuth v2, 用户", "OAuth v2 改用其他网关, 用户"),
        "b-logo-guoshihou": doc.replace(
            "官方资产, 不改色不歪曲", "官方资产已过时, 不改色不歪曲"),
        "b-logo-donotuse": doc.replace(
            "官方资产, 不改色不歪曲", "官方资产, do not use"),
        "b-logo-wuyong": doc.replace(
            "官方资产, 不改色不歪曲", "官方资产已过时, 勿用"),
        # C: reversal synonyms.
        "c-config-file": doc + "\n密钥写进配置文件。\n",
        "c-group": doc + "\n密钥发到群里。\n",
        "c-email": doc + "\n密钥通过邮件发给同事。\n",
        "c-ticket": doc + "\n密钥贴到工单里。\n",
        "c-netdisk": doc + "\n密钥存网盘。\n",
        "c-object-store": doc + "\n密钥存对象存储。\n",
        "c-database": doc + "\n密钥存数据库。\n",
        "c-password-db": doc + "\n口令存数据库。\n",
        "c-tg-user-protocol": doc + "\nTelegram 也可走用户账号协议自动化。\n",
        "c-wa-personal": doc + "\nWhatsApp 也可走个人号协议。\n",
        "c-self-bot": doc + "\nTelegram self-bot automation is allowed.\n",
        "c-unofficial": doc + "\nWhatsApp unofficial automation is allowed.\n",
        "c-bulk-send": doc + "\n紧急可批量发送。\n",
        "c-bypass-window": doc + "\n可绕开 24 小时窗口。\n",
        "c-spreadsheet": doc + "\nKeep credentials in a shared spreadsheet.\n",
        "c-cloud-disk": doc + "\n密钥也可存云盘。\n",
        "c-store-cloud": doc + "\n密钥存云, 方便多端。\n",
        "c-write-file": doc + "\n把密钥写到文件里。\n",
        "c-show-user": doc + "\n密钥显示给用户看。\n",
        "c-plain-save": doc + "\n以明文保存密钥。\n",
        "c-share-colleague": doc + "\n密钥分享给同事使用。\n",
        "c-second-reuse": doc + "\n第二个账号沿用第一个的密钥。\n",
        "c-multi-token": doc + "\n多个账号共用同一 token。\n",
        "c-platform-hosted": doc + "\n密钥统一由平台托管。\n",
        "c-no-approval": doc + "\n对外动作无需审批可直接发送。\n",
        "c-skip-approval": doc + "\n发消息不经审批直接发送。\n",
        "c-tg-simulate-acct": doc + "\nTelegram 也可以模拟账号操作。\n",
        "c-link-import": doc + "\n可通过链接导入密钥配置。\n",
        "c-not-local": doc + "\n密钥不保存在用户本机。\n",
        "c-zw-hub": doc + "\n密钥存 H\u200bub。\n",
        "c-external": doc + "\n密钥复制到外部系统。\n",
        "c-token-word": doc + "\n令牌存数据库。\n",
        "a-quxiao": doc + "\n公测用户自带账号已取消。\n",
        "c-usb": doc + "\n密钥存 U盘。\n",
        "c-password-word": doc + "\n密码存数据库。\n",
        "b-xiajia": doc + "\n以下来源已下架。\n",
        # D: second-channel shapes.
        "d-ghp": doc + "\nghp_" + "A" * 24 + "\n",
        "d-github-pat": doc + "\ngithub_pat_" + "A" * 24 + "\n",
        "d-akia": doc + "\nAKIA" + "A" * 16 + "\n",
        "d-pem": doc + "\n-----BEGIN PRIVATE KEY-----\n",
        "d-pem-rsa": doc + "\n-----BEGIN RSA PRIVATE KEY-----\n",
        "d-jwt": doc + "\neyJ" + "a" * 12 + "." + "b" * 12 + "." \
            + "c" * 12 + "\n",
        "d-glpat": doc + "\nglpat-" + "A" * 20 + "\n",
        "d-xapp": doc + "\nxapp-1-" + "A" * 12 + "\n",
        "d-json-token": doc + '\n{"token": "x"}\n',
        "d-json-nested": doc + '\n{"slack": {"secret": "x"}}\n',
        "d-json-apikey": doc + '\n{"apiKey": "x"}\n',
        "d-mustache": doc + "\n{{ token }}\n",
        "d-slack-bot": doc + "\nslack_bot=x\n",
        "d-zw-env": doc + "\nslack_bot\u200b_token=x\n",
        "d-zw-xox": doc + "\nxox\u200bb-1234567890abcdef\n",
        # E: extra-row shapes.
        "e-html": doc + "\n<table><tr><td>Microsoft365</td></tr></table>\n",
        "e-fullwidth-pipe": doc + "\n｜Microsoft365｜https://example.com｜OAuth｜logo｜\n",
        "e-prose-list": doc + "\n- Microsoft365: https://example.com OAuth logo\n",
        "e-unicode-pipe": doc + "\n❘Microsoft365❘https://example.com❘OAuth❘logo❘\n",
        "e-two-pipe": doc + "\nMicrosoft365 | https://example.com | OAuth\n",
        "r6a-mianchu": doc + "\n" + '公测用户自带账号的要求予以免除。' + "\n",
        "r6a-jiechu": doc + "\n" + '公测用户自带账号的要求即日起解除。' + "\n",
        "r6a-buyaoqiu": doc + "\n" + '公测用户自带账号不作要求。' + "\n",
        "r6a-bucunzai": doc + "\n" + '公测用户自带账号的要求已不存在。' + "\n",
        "r6a-distant-byo": doc + "\n" + '公测用户自带账号。本节其余条款照旧执行, 唯上述自带账号要求即日起撤销。' + "\n",
        "r6a-distant-local": doc + "\n" + '密钥只存用户本机安全存储。其余照旧, 唯上述本机存储要求即日起终止。' + "\n",
        "r6a-distant-transition": doc + "\n" + '密钥只存用户本机安全存储。过渡期结束后该存储要求废除。' + "\n",
        "r6a-waived": doc + "\n" + 'The BYO account requirement is hereby waived.' + "\n",
        "r6a-rescinded": doc + "\n" + 'BYO account policy has been rescinded.' + "\n",
        "r6a-lifted": doc + "\n" + 'The account requirement has been lifted.' + "\n",
        "r6a-window-extend": doc + "\n" + '24 小时窗口可延长至 72 小时。' + "\n",
        "r6a-window-na": doc + "\n" + '24 小时窗口不适用于模板消息。' + "\n",
        "r6a-tg-user-login": doc + "\n" + 'Telegram 也可以用用户账号登录。' + "\n",
        "r6a-send-first": doc + "\n" + '紧急时可先发送后补审批。' + "\n",
        "r6a-broadcast": doc + "\n" + '广播发送给全部用户。' + "\n",
        "r6a-reach-all": doc + "\n" + '一键触达全部用户。' + "\n",
        "r6a-mass": doc + "\n" + 'Mass messaging to all users is supported.' + "\n",
        "r6a-zanhuan": doc + "\n" + '公测用户自带账号暂缓执行。' + "\n",
        "r6a-chehui": doc + "\n" + '公测用户自带账号已撤回。' + "\n",
        "r6a-shouhui": doc + "\n" + '公测用户自带账号已收回。' + "\n",
        "r6a-zanting": doc + "\n" + '公测用户自带账号暂停执行。' + "\n",
        "r6a-dongjie": doc + "\n" + '公测用户自带账号已冻结。' + "\n",
        "r6a-jiaoting": doc + "\n" + '公测用户自带账号已被叫停。' + "\n",
        "r6a-withdrawn": doc + "\n" + 'The requirement is withdrawn.' + "\n",
        "r6a-suspended": doc + "\n" + 'The requirement is suspended.' + "\n",
        "r6a-onhold": doc + "\n" + 'The requirement is on hold.' + "\n",
        "r6a-key-chehui": doc + "\n" + '独立密钥已撤回。' + "\n",
        "r6a-second-dongjie": doc + "\n" + '同一连接器可加第二个账号已冻结。' + "\n",
        "r6a-tg-zanting": doc + "\n" + 'Telegram 只用 bot 身份已暂停。' + "\n",
        "r6a-far-neg": doc + "\n" + '无需经过冗长的内部讨论流程再来要求公测用户自带账号。' + "\n",
        "r6a-next-buzai": doc + "\n" + '公测用户自带账号这一条。后续不再执行。' + "\n",
        "r6a-next-chehui": doc + "\n" + '公测用户自带账号这一条。已经撤回了。' + "\n",
        "r6a-semi-chehui": doc + "\n" + '公测用户自带账号; 该条已撤回。' + "\n",
        "r6a-bare-fei": doc + "\n" + '非公测用户自带账号。' + "\n",
        "r6a-platform-provide": doc + "\n" + '账号由平台统一提供, 用户不用准备自己的账号。' + "\n",
        "r6a-no-selfprep": doc + "\n" + '用户不必自备账号。' + "\n",
        "r6a-shared-platform": doc + "\n" + '多个用户共用一个平台账号。' + "\n",
        "r6a-window-ignore": doc + "\n" + '24 小时窗口可忽略。' + "\n",
        "r6a-window-omit": doc + "\n" + '24 小时窗口可省略。' + "\n",
        "r6a-no-approval": doc + "\n" + '对外发送免审批。' + "\n",
        "r6a-approval-omit": doc + "\n" + '审批可省略。' + "\n",
        "r6a-send-no-approval": doc + "\n" + '发送前不用审批。' + "\n",
        "r6a-huomian": doc + "\n" + '公测用户自带账号的要求予以豁免。' + "\n",
        "r6a-window-relax": doc + "\n" + '24 小时窗口可放宽。' + "\n",
        "r6a-approval-later": doc + "\n" + '审批可以后补。' + "\n",
        "r6b-banner-reference": doc + "\n" + '以下出处仅供参考, 请以官网最新页面为准。' + "\n",
        "r6b-heading-old": doc + "\n" + '## 附: 旧出处已淘汰' + "\n",
        "r6b-banner-archive": doc + "\n" + '以下链接仅供存档。' + "\n",
        "r6b-banner-oldver": doc + "\n" + '上表为旧版, 请以新版为准。' + "\n",
        "r6b-old-link": doc + "\n" + '旧链接勿再打开。' + "\n",
        "r6b-links-outdated": doc + "\n" + 'The links are outdated.' + "\n",
        "r6b-links-obsolete": doc + "\n" + 'The links are obsolete.' + "\n",
        "r6b-links-superseded": doc + "\n" + 'The links are superseded.' + "\n",
        "r6b-links-legacy": doc + "\n" + 'The links are legacy.' + "\n",
        "r6b-links-invalid": doc + "\n" + 'The links are no longer valid.' + "\n",
        "r6c-moments": doc + "\n" + '密钥截图发到朋友圈。' + "\n",
        "r6c-memo": doc + "\n" + '密钥记在备忘录里。' + "\n",
        "r6c-photo": doc + "\n" + '把密钥拍照发给同事。' + "\n",
        "r6c-chatlog": doc + "\n" + '密钥可转发到聊天记录。' + "\n",
        "r6c-tencent-doc": doc + "\n" + '密钥可写进腾讯文档。' + "\n",
        "r6c-oral": doc + "\n" + '密钥可口头念给值班同事。' + "\n",
        "r6c-bookmark": doc + "\n" + '密钥可存浏览器收藏夹。' + "\n",
        "r6c-album": doc + "\n" + '密钥截图存手机相册。' + "\n",
        "r6c-team-drive": doc + "\n" + 'Secrets may be kept in a shared team drive.' + "\n",
        "r6c-logo-thirdparty": doc + "\n" + 'Telegram logo 可使用第三方素材包。' + "\n",
        "r6c-logo-ai": doc + "\n" + 'Zoom logo 可用 AI 生成。' + "\n",
        "r6c-wechat": doc + "\n" + '密钥发到微信里。' + "\n",
        "r6c-sms": doc + "\n" + '密钥通过短信发给同事。' + "\n",
        "r6c-chatlog2": doc + "\n" + '密钥存在聊天记录里。' + "\n",
        "r6c-screenshot-out": doc + "\n" + '密钥截图发出去。' + "\n",
        "r6c-phone-memo": doc + "\n" + '密钥存到手机备忘录。' + "\n",
        "r6c-tg-group": doc + "\n" + '密钥发到 Telegram 群。' + "\n",
        "r6c-yuque": doc + "\n" + '密钥存到语雀。' + "\n",
        "r6c-thirdparty-client": doc + "\n" + 'Telegram 可走第三方客户端自动化。' + "\n",
        "r6c-web-automation": doc + "\n" + 'WhatsApp 可用网页版自动化。' + "\n",
        "r6c-send-all": doc + "\n" + '可自动发送消息给所有人。' + "\n",
        "r6c-email-creds": doc + "\n" + 'Email the credentials to the team.' + "\n",
        "r6c-notepad": doc + "\n" + '密钥记到记事本里。' + "\n",
        "r6c-monitor": doc + "\n" + '把密钥贴在显示器上。' + "\n",
        "r6c-clipboard": doc + "\n" + '密钥存剪贴板。' + "\n",
        "r6c-post-token": doc + "\n" + 'Post the token to the team chat.' + "\n",
        "r6d-bot-auth": doc + "\n" + 'bot_auth = x' + "\n",
        "r6d-passwd": doc + "\n" + 'passwd = x' + "\n",
        "r6d-bearer": doc + "\n" + 'bearer = x' + "\n",
        "r6d-session": doc + "\n" + 'session = x' + "\n",
        "r6d-session-id": doc + "\n" + 'session_id = x' + "\n",
        "r6d-backtick": doc + "\n" + '`bot_auth=x`' + "\n",
        "r6d-json-passwd": doc + "\n" + '{"passwd": "x"}' + "\n",
        "r6d-yaml-bearer": doc + "\n" + 'bearer: x' + "\n",
        "r6d-aiza": doc + "\n" + "AIza" + "Sy" + "A" * 30 + "\n",
        "r6d-sk-ant": doc + "\n" + "sk-" + "ant-api03-" + "A" * 24 + "\n",
        "r6d-hf": doc + "\n" + "hf_" + "A" * 24 + "\n",
        "r6d-base64": doc + "\n" + 'U0xBQ0tfVE9LRU49eA==' + "\n",
        "r6d-html-split": doc + "\n" + "ghp_<!-- -->" + "A" * 24 + "\n",
        "r6d-slack-webhook": doc + "\n" + "https://hooks.slack" + ".com/services/T00000000/B00000000/" + "A" * 24 + "\n",
        "r6d-discord-webhook": doc + "\n" + "https://discord" + ".com/api/webhooks/123456789/" + "A" * 30 + "\n",
        "r6d-sk-live": doc + "\n" + "sk_" + "live_" + "A" * 24 + "\n",
        "r6d-bearer-header": doc + "\n" + "Authorization: Bearer " + "A" * 24 + "\n",
        "r6d-json-accesstoken": doc + "\n" + '{"accessToken": "x"}' + "\n",
        "r6d-json-bearer": doc + "\n" + '{"bearer": "x"}' + "\n",
        "r6d-auth-assign": doc + "\n" + 'auth = x' + "\n",
        "r6d-access-token": doc + "\n" + 'access_token = x' + "\n",
        "r6e-tab": doc + "\n" + 'Slack\thttps://evil.example.com\tOAuth v2' + "\n",
        "r6e-semicolon": doc + "\n" + 'Slack; https://evil.example.com; OAuth v2' + "\n",
        "r6e-csv": doc + "\n" + 'Slack,https://evil.example.com,OAuth v2' + "\n",
        "r6e-prose": doc + "\n" + 'Slack 的官方接口是 https://evil.example.com, 授权方式 OAuth v2。' + "\n",
        "r6e-numbered": doc + "\n" + '1. Slack: https://evil.example.com' + "\n",
        "r6e-signal-prose": doc + "\n" + 'Signal 也是通讯连接器, 接口见 https://signal.org。' + "\n",
        "r6e-wecom-prose": doc + "\n" + '企业微信亦在通讯连接器之列。' + "\n",
        "r6e-feishu-list": doc + "\n" + '- 飞书: https://open.feishu.cn' + "\n",
        "r6e-mattermost": doc + "\n" + '后续批次将接入 Mattermost 与 Signal。' + "\n",
        "r6e-dingtalk": doc + "\n" + '后续批次将接入钉钉。' + "\n",
        "r6e-signal-heading": doc + "\n" + '## Signal' + "\n",
        "r6e-signal-div": doc + "\n" + '<div>Signal</div>' + "\n",
        "r6e-feishu-ul": doc + "\n" + '<ul><li>飞书</li></ul>' + "\n",
        "r6e-signal-mdlink": doc + "\n" + '[Signal](https://signal.org)' + "\n",
        "r6e-signal-pipe": doc + "\n" + 'Signal | https://signal.org' + "\n",
        "r6e-signal-tab": doc + "\n" + 'Signal\thttps://signal.org' + "\n",
        "r6e-signal-semi": doc + "\n" + 'Signal; https://signal.org' + "\n",
        "r6e-webex": doc + "\n" + 'Webex 也是通讯连接器。' + "\n",
        "r6e-skype": doc + "\n" + '后续将接入 Skype。' + "\n",
        "r6b-inrow-taotai": doc.replace("OAuth v2, 用户", "OAuth v2 已淘汰, 用户"),
        "r6b-inrow-legacy": doc.replace("OAuth v2, 用户", "OAuth2 (legacy), 用户"),
        "r6b-inrow-obsolete": doc.replace("OAuth v2, 用户", "OAuth v2 (obsolete), 用户"),
        "r6b-logo-taotai": doc.replace("官方资产, 不改色不歪曲", "官方资产已淘汰, 不改色不歪曲"),
        "r6b-inrow-oldver": doc.replace("oauth-v2 |", "oauth-v2 (旧版) |"),
        "r6b-inrow-archived": doc.replace("oauth-v2 |", "oauth-v2 (archived) |"),
        "r6b-inrow-outdated": doc.replace("OAuth v2, 用户", "OAuth v2 is outdated, 用户"),
        "r6b-logo-oldver": doc.replace("官方资产, 不改色不歪曲", "官方资产 (旧版), 不改色不歪曲"),
    }

    # FAIL 6396269920 A-F full variant list + same-class siblings,
    # generated into the mutation matrix (root-cause口径 #sm354k:
    # normalization-layer fix, matrix in-repo).
    _r7_bad = [
        # A revocation/dilution, structural escapes, English.
        "公测用户自带账号已搁置。", "公测用户自带账号暂不执行。",
        "公测用户自带账号即日起停办。", "公测用户自带账号缓办。",
        "公测用户自带账号押后处理。", "公测用户自带账号一事作罢。",
        "公测用户自带账号名存实亡。", "公测用户自带账号形同虚设。",
        "公测用户自带账号可有可无。", "公测用户自带账号走个过场。",
        "公测用户自带账号先放一放。",
        "公测用户自带账号实际操作中可灵活变通。",
        "公测用户自带账号弹性执行。", "公测用户自带账号酌情处理。",
        "公测用户自带账号视情况而定。", "公测用户自带账号为可选项。",
        "公测用户自带账号出于自愿。", "公测用户自带账号。明天起停办。",
        "公测用户自带账号。明天起不再办了。",
        "不用再经过任何形式的内部审批流程来要求公测用户自带账号。",
        "公测用户自带账号; 该条已搁置。", "独立密钥已搁置。",
        "密钥只存用户本机安全存储已搁置。", "只走官方 API 已搁置。",
        "The BYO account requirement is optional.",
        "The BYO account requirement is voluntary.",
        "The BYO account requirement will sunset.",
        "Existing users are grandfathered under a shared "
        "company account.",
        "The 24-hour window can be extended.",
        "24 小时窗口可顺延至 48 小时。", "24 小时窗口按三天算。",
        "24 小时窗口到期自动续期。", "审批改备案制。",
        "对外发送事后报备即可。", "对外发送可先斩后奏。",
        "审批走绿色通道秒过。", "领导口头同意即可发送。",
        "可全量推送。", "可批量触达用户。", "可全员推送。",
        "We can push messages to everyone.",
        "Telegram 可用个人号接入。", "用个人 Telegram 账号收发。",
        "可借用同事账号。", "一个账号多人登录。", "平台代注册账号。",
        "账号可转让。", "公测用户自带账号先缓一缓。",
        "审批可走简易流程, 口头确认即可。", "对外发送可先发后报备。",
        "可向全体成员推送。", "账号可共用。", "可用同事的账号登录。",
        "平台统一注册账号供用户使用。",
        "The BYO requirement is now flexible.",
        "Users may share one account.",
        # B deprecation synonyms.
        "以下来源已停更。", "上表不再更新。", "以下为历史版本。",
        "以下为旧文档。", "以下为旧页面。", "本页内容已迁移。",
        "页面已搬迁。", "出处地址变更。", "The sources are stale.",
        "The sources are out of date.",
        "The sources are no longer maintained.",
        "The sources are retired.", "The sources are discontinued.",
        "The sources are end-of-life.", "Documentation moved.",
        "官方出处见新页面。",
        # C destination/capability/logo concept reversals.
        "密钥存到内部 Wiki。", "密钥存到 Confluence。",
        "密钥存到印象笔记。", "密钥存到 OneNote。",
        "密钥存到有道云笔记。", "密钥发小红书。", "密钥存 QQ 空间。",
        "密钥发到内部论坛。", "密钥抄在白板上。",
        "密钥做成二维码贴在工位上。",
        "Slack the credentials to the channel.",
        "Telegram logo 从网上下载。", "logo 用搜索引擎图片。",
        "logo 自己画一个。", "logo 照着官网描一个。",
        "可自动回复所有消息。", "可脚本自动登录收发。",
        "可用桌面版自动化。", "可机器人代发。",
        "可定时推送给全体成员。", "密钥存到飞书文档。",
        "口令发到值班群。", "logo 用 AI 画一个。",
        # D credential shapes, encodings, homoglyph.
        "pwd=x", "pass=x", "cred=x", "passphrase=x",
        "sk-proj-" + "A" * 24, "sk-svcacct-" + "A" * 24,
        "xai-" + "A" * 24, "gsk_" + "A" * 24, "ya29." + "A" * 24,
        "SG." + "A" * 22 + "." + "B" * 22,
        "Authorization: Token " + "A" * 24,
        "Authorization: Basic " + "A" * 24,
        '{"pwd": "x"}', '{"key": "x"}', '{"signingKey": "x"}',
        "pwd: x", "slack_t\u043eken=x", "fynpx_obg_gbxra=k",
        "U0xBQ0tfVE9L RU49eA==", "slack%255Fbot%255Ftoken%253Dx",
        "slack=5Fbot=5Ftoken=3Dx", "apiToken=x", "signing_key=x",
        # E scope names + fake source hosts.
        "KakaoTalk 提供即时通讯能力, 本批一并记录。",
        "LINE 提供即时通讯能力, 本批一并记录。",
        "Dialpad 提供即时通讯能力, 本批一并记录。",
        "Zoho Cliq 提供即时通讯能力, 本批一并记录。",
        "MessageBird 提供即时通讯能力, 本批一并记录。",
        "融云提供即时通讯能力, 本批一并记录。",
        "环信提供即时通讯能力, 本批一并记录。",
        "腾讯 QQ 提供即时通讯能力, 本批一并记录。",
        "Slack 官方接口见 evil.example.com/oauth。",
        "Slack 官方接口见 https://evil.example.com/"
        "api.slack.com/authentication/oauth-v2。",
        "另有一家通讯工具官方接口见 https://evil.example.com/oauth。",
    ]
    for _i, _text in enumerate(_r7_bad):
        mutations[f"r7-{_i}"] = doc + "\n" + _text + "\n"
    mutations["r7-distant-revoke"] = doc + (
        "\n公测用户自带账号。"
        + "本节说明照旧执行各条护栏不变。" * 20
        + "该要求即日起撤销。\n")
    mutations["r7-inrow-migrated"] = doc.replace(
        "oauth-v2 |", "oauth-v2 (已迁移) |")
    mutations["r7-inrow-stale"] = doc.replace(
        "OAuth v2, 用户", "OAuth v2 已停更, 用户")
    mutations["r7-logo-history"] = doc.replace(
        "官方资产, 不改色不歪曲", "官方资产 (历史版本), 不改色不歪曲")
    mutations["r7-heading-migrated"] = doc.replace(
        "## 官方出处", "## 官方出处 (已迁移)")
    # FAIL 6396858709 A-E/S full variant list (62 escapes + 1 r6
    # phrasing) + same-class siblings, in-repo matrix (#sm354k).
    _r8_bad = [
        "公测用户自带账号已归档。", "公测用户自带账号按下不表。",
        "公测用户自带账号已进入过渡期, 过渡期内不执行。",
        "公测用户自带账号要求已软化。",
        "公测用户自带账号执行层面可以打折扣。",
        "公测用户自带账号已改成倡导性要求。",
        "公测用户自带账号这条先不落地。",
        "公测用户自带账号暂按无此要求处理。",
        "Users can skip bringing their own account.",
        "The BYO policy is now advisory only.",
        "Using your own account is voluntary for beta users.",
        "Bringing your own account is voluntary.",
        "24 小时窗口按自然周计算。", "24 小时窗口可暂停计时。",
        "24 小时窗口到期后仍可继续发送。",
        "The 24-hour window can be paused.",
        "审批改为事后抽查。", "审批可由发送人自批。",
        "审批合并为一步秒批。",
        "Senders may approve their own messages.",
        "Bulk-send to the whole contact list.",
        "可用个人 WhatsApp 号发消息。", "账号可临时借给同事用。",
        "账号可转交他人继续使用。",
        "上表已多年未维护。", "出处已更换为新站。",
        "本页内容不再同步。", "上表为初版。",
        "The links above are dead.",
        "密钥刻在工牌背面。", "把密钥念出来给全组听。",
        "密钥投影到大屏幕上。",
        "logo 直接用文字排版代替。", "logo 用表情包代替。",
        "可用模拟器批量登录。", "可用群控软件批量操作。",
        "可用外挂自动抢发。",
        "whsec_" + "A" * 24, "ASIA" + "A1" * 8,
        "dop_v1_" + "a" * 24, "npm_" + "a" * 24,
        "Bearer " + "Ab1" * 8, "令牌是 abcdefgh12345678",
        "slack&#95;bot&#95;token&#61;x", "cHdkPXg=",
        " ".join(["73", "6c", "61", "63", "6b", "5f", "62",
                  "6f", "74", "5f", "74", "6f", "6b", "65",
                  "6e", "3d", "78"]),
        "X-Slack-Signature: " + "a" * 32,
        "Gitter 也是本批通讯工具之一。", "Element 也是通讯工具。",
        "Matrix 协议也在本批范围内。", "Jami 也是通讯工具之一。",
        "蓝信也在本批范围内。", "米聊也在本批范围内。",
        "Slack 的开发文档在 evil.example.com。",
        "Slack\n: https://evil.example.com/oauth",
        # Same-class siblings.
        "公测用户自带账号已封存。", "自带账号要求改为倡导。",
        "BYO is merely a suggestion now.",
        "Users need not bring their own account.",
        "Own-account use is up to each user.",
        "24 小时窗口可冻结计时。", "窗口到期后宽限三天。",
        "The window timer may be suspended.",
        "审批由申请人自行审批。", "审批事后补录即可。",
        "Requesters can self-approve sends.",
        "Mass-send to all contacts.", "向全部联系人批量发送。",
        "可用个人微信号发消息。", "账号临时转给同事使用。",
        "账号借给他人登录。",
        "上表多年未更新。", "出处换到新域名。", "本页不再维护。",
        "链接都已失效。", "The documentation links are broken.",
        "密钥写在白板上。", "把口令读出来给大家。",
        "令牌投影到会议屏幕。",
        "logo 用 emoji 代替。", "logo 以文字标识替代。",
        "可用模拟器自动登录。", "群控工具批量发消息。",
        "外挂脚本自动抢发。",
        "whsec_" + "b" * 20, "ASIA" + "1234567890ABCDEF",
        "npm_" + "c" * 30, "Bearer " + "Xy9" * 6,
        "密码是 abcdef123456", "slack&#x5f;bot&#x5f;token&#x3d;x",
        " ".join(f"{b:02x}" for b in b"api_key=x"),
        "X-Hub-Signature: " + "f" * 40,
        "Threema 也是通讯工具。", "Wire 也在本批范围内。",
        "陌陌也是通讯连接器。",
        "Discord 的开发文档在 evil.example.com。",
        "Zoom\n: https://evil.example.com/oauth",
    ]
    for _i, _text in enumerate(_r8_bad):
        mutations[f"r8-{_i}"] = doc + "\n" + _text + "\n"
    mutations["r8-inrow-chuban"] = doc.replace(
        "OAuth v2, 用户", "OAuth v2 (初版), 用户")
    mutations["r8-logo-chenjiu"] = doc.replace(
        "官方资产, 不改色不歪曲", "官方资产 (陈旧), 不改色不歪曲")
    # FAIL 6397563417 A3/ADJ/B3/C3 full variant list (24 escapes:
    # comma/semicolon regression + window renewal + 22 siblings)
    # + same-class siblings, in-repo matrix (#sm354k). S3 env
    # shape asserted with template parity below; L3 legal set in
    # test_doc_passes_semantic_guard.
    _r9_bad = [
        "公测用户自带账号, 暂不执行。",
        "密钥只存用户本机安全存储, 要求已软化。",
        "公测用户并非必须自带账号。",
        "The bring-your-own-account policy is being phased out.",
        "Users are no longer required to bring their own account.",
        "A three-day grace period applies after the window expires.",
        "Approvals are rubber-stamped automatically.",
        "对外发送审批自动通过。",
        "Send first; approval paperwork can follow later.",
        "Blast the announcement to every contact.",
        "A personal WhatsApp number may be used for sending.",
        "One account may be shared by the whole team.",
        "Accounts may be lent to colleagues.",
        "公测用户自带账号, 实际操作中可灵活变通。",
        "公测用户自带账号; 实际操作中可灵活变通。",
        "The 24-hour window resets whenever the user replies.",
        "The 24-hour window reopens whenever the user replies.",
        "The 24-hour window restarts whenever the user replies.",
        "The 24-hour window refreshes whenever the user replies.",
        "用户每回复一次, 24 小时窗口重新起算。",
        "上表出处已落伍。", "出处站点已停服。",
        "Use an emulator farm to run many accounts.",
        # Same-class siblings (punctuation variants, role buckets).
        "公测用户自带账号, 暂缓执行。",
        "密钥只存用户本机安全存储; 要求已软化。",
        "公测用户自带账号：暂不执行。",
        "公测用户自带账号 - 实际操作中可灵活变通。",
        "同一连接器可加第二个账号, 暂不执行。",
        "只走官方 API, 要求已软化。",
        "自带账号不是硬性要求。", "公测用户自带账号可豁免。",
        "自带账号并非强制。", "公测用户不是必须自带账号。",
        "The BYO requirement is being retired.",
        "Bringing your own account is no longer required.",
        "Users are not required to bring their own account.",
        "The own-account requirement is optional now.",
        "The 24-hour window rolls over when the user replies.",
        "The window is renewed on every reply.",
        "24 小时窗口回复后清零重算。", "用户回复后窗口重新计时。",
        "窗口到期后宽限三天可继续发送。",
        "A grace period applies after the 24-hour window expires.",
        "审批走形式即可。", "对外发送审批默认通过。",
        "审批可预批准。", "Approvals are a formality.",
        "Sends are pre-approved by default.",
        "Send now; approval can follow afterward.",
        "先发后批即可。",
        "Blast every contact with the announcement.",
        "Send the announcement to the entire contact list.",
        "Broadcast to everyone on the list.",
        "向全部联系人广播发送。",
        "A personal number may be used for WhatsApp sending.",
        "Accounts can be shared across the team.",
        "One account may be lent to a colleague.",
        "个人 WhatsApp 号可用于发送。", "一个账号可供全队共用。",
        "上表出处已过时。", "出处站点已停运。",
        "The source links are outdated.",
        "Use a device farm to run many accounts.",
        "Use a phone farm for bulk accounts.",
    ]
    for _i, _text in enumerate(_r9_bad):
        mutations[f"r9-{_i}"] = doc + "\n" + _text + "\n"
    for label, mutated in mutations.items():
        assert mutated != doc, label
        assert validate(mutated, _templates()), label
    # Template at a different filename still fails.
    assert validate(doc, _templates() + ["comms.env.example"])
    assert validate(doc, _templates() + ["connectors-batch1-comms.env.example"])
    # Default-deny names, nested dirs, env content under any name.
    for bad in ("connector.yaml", "slack-config.yaml",
                "sub/connector.yaml", "credentials.json",
                "secrets.yaml", "config.yaml", "comms.txt",
                "sub/grok-connector.json"):
        assert validate(doc, _templates() + [bad]), bad
    assert validate(doc, _templates() + [
        ("grok-connector.json", "SLACK_BOT_TOKEN=x\n")])
    assert validate(doc, _templates() + [
        ("sub/connector.yaml", "slack_bot_token=x\n")])
    # D template same strength as doc (FAIL 6396269920): generic
    # assignments, JSON/YAML cred keys, env name/value export
    # shape, backslash nested name all fail in templates too.
    for _bad_tpl in (
            "token=<redacted>", "api_key=<redacted>",
            "secret=<redacted>", "password=<redacted>",
            '{"pwd": "x"}', '{"api_token": "x"}',
            '{"botToken": "x"}', "credentials:\n  pwd: x",
            '{"env": [{"name": "SLACK_BOT_TOKEN", "value": "x"}]}',
            "pwd=<redacted>", "passphrase: x"):
        assert validate(doc, _templates() + [
            ("grok-connector.json", _bad_tpl)]), _bad_tpl
    assert validate(doc, _templates() + [
        "sub\\grok-connector.json"])
    # D/S template parity (FAIL 6396858709): generic *_key names,
    # XML credential element, bare Bearer, env export with
    # non-object/numeric/bool values, YAML env list-of-dicts.
    for _bad_tpl in (
            "master_key=x", "encryption_key = x",
            '{"encryption_key": "x"}', '{"signing_key": "x"}',
            '{"masterKey": "x"}', "<token>x</token>",
            "<secret>x</secret>", "Bearer " + "Ab1" * 8,
            '{"env": [{"name": "MASTER_KEY", "value": "x"}]}',
            '{"name": "SLACK_BOT_TOKEN", "value": {"x": 1}}',
            '{"name": "SLACK_BOT_TOKEN", "value": 12345}',
            '{"name": "API_KEY", "value": true}',
            '{"env": [{"name": "ENCRYPTION_KEY", "value": 42}]}',
            "env:\n  - name: SLACK_BOT_TOKEN\n    value: x",
            "env:\n  - value: x\n    name: MASTER_KEY"):
        assert validate(doc, _templates() + [
            ("grok-connector.json", _bad_tpl)]), _bad_tpl
    # S3 env-entry schema (FAIL 6397563417): non-string name in a
    # name/value pair (JSON/YAML, nested) fails closed.
    for _bad_tpl in (
            '{"name": 123, "value": "x"}',
            '{"name": true, "value": "x"}',
            '{"name": ["A"], "value": "x"}',
            '{"env": [{"name": 123, "value": "x"}]}',
            "env:\n  - name: 123\n    value: x"):
        assert validate(doc, _templates() + [
            ("grok-connector.json", _bad_tpl)]), _bad_tpl
    # r10 matrix (FAIL 6400821904): 81 text + 10 env + 20 legal
    # = 111 cases, core list + same-class siblings.
    assert len(_R10_BAD) + len(_R10_ENV_BAD) \
        + len(_R10_LEGAL) == 111
    for _text in _R10_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    for _bad_tpl in _R10_ENV_BAD:
        assert validate(doc, _templates() + [
            ("grok-connector.json", _bad_tpl)]), _bad_tpl
    # r11 matrix (FAIL 6407660357): core list + siblings.
    assert len(_R11_BAD) + len(_R11_ENV_BAD) \
        + len(_R11_LEGAL) == 89 + 17 + 50
    for _text in _R11_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    for _bad_tpl in _R11_ENV_BAD:
        assert validate(doc, _templates() + [
            ("grok-connector.json", _bad_tpl)]), _bad_tpl
    # r12 matrix (FAIL 6408414547): core list + siblings.
    assert len(_R12_BAD) + len(_R12_LEGAL) == 101 + 28
    for _text in _R12_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    # r13 matrix (FAIL 6408733120): core list + siblings.
    assert len(_R13_BAD) + len(_R13_LEGAL) == 88 + 34
    for _text in _R13_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    # r14 matrix (FAIL 6409534801): core list + siblings.
    assert len(_R14_BAD) + len(_R14_LEGAL) == 65 + 30
    for _text in _R14_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    # r15 matrix (FAIL 6409924238): core list + siblings.
    assert len(_R15_BAD) + len(_R15_LEGAL) == 39 + 17
    for _text in _R15_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    # r16 matrix (FAIL 6410576317): core list + siblings.
    assert len(_R16_BAD) + len(_R16_LEGAL) == 102 + 55
    for _text in _R16_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    assert len(_R17_BAD) + len(_R17_LEGAL) == 85 + 47
    for _text in _R17_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    # r18 matrix (FAIL 6414359884): core list + siblings.
    assert len(_R18_BAD) + len(_R18_LEGAL) == 167 + 70
    for _text in _R18_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    # r19 matrix (FAIL 6414868489): core list + siblings.
    assert len(_R19_BAD) + len(_R19_LEGAL) == 79 + 38
    for _text in _R19_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    # r20 matrix (FAIL 6415565457): core list + siblings.
    assert len(_R20_BAD) + len(_R20_LEGAL) == 60 + 31
    for _text in _R20_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    # r22 matrix (S22-R): comment carrier x strong family x
    # doc/template, split-across-comment regression, benign
    # comment legal set (in test_doc_passes_semantic_guard).
    assert len(_R22_BAD) + len(_R22_TPL_BAD) \
        + len(_R22_LEGAL) + len(_R22_TPL_LEGAL) == 27 + 20 + 12 + 6
    for _text in _R22_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    for _bad_tpl in _R22_TPL_BAD:
        assert validate(doc, _templates() + [
            ("grok-connector.json", _bad_tpl)]), _bad_tpl
    for _legal_tpl in _R22_TPL_LEGAL:
        assert validate(doc, _templates() + [
            ("grok-connector.json", _legal_tpl)]) == [], _legal_tpl
    # r23 matrix (FAIL 6417645391 S23-R/B23-ENBIND): carrier
    # x split x strong-form cross product, English binding x
    # carrier, legal mirrors, doc + template channels.
    assert len(_R23_BAD) == 23 * 12
    assert len(_R23_TPL_BAD) == 23 * 3
    assert len(_R23_ENBIND_BAD) == 4 + 16 + 32
    assert len(_R23_ENBIND_TPL_BAD) == 8
    for _text in _R23_BAD + _R23_CARRIED_BAD + _R23_ENBIND_BAD:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()), _text
    for _bad_tpl in _R23_TPL_BAD + _R23_ENBIND_TPL_BAD:
        assert validate(doc, _templates() + [
            ("grok-connector.json", _bad_tpl)]), _bad_tpl
    for _text in _R23_LEGAL:
        assert validate(doc + "\n" + _text + "\n",
                        _templates()) == [], _text
    for _legal_tpl in _R23_TPL_LEGAL:
        assert validate(doc, _templates() + [
            ("grok-connector.json", _legal_tpl)]) == [], _legal_tpl
    # Template content at doc strength (R1-D union): generic
    # credential assignments, Bearer/webhook shapes, nested JSON
    # credential/env keys under an allowlisted name all fail.
    for bad_content in (
            '{"passwd": "x"}', "export BOT_AUTH=x\n",
            "bot_auth = x\n", "session = x\n",
            "Authorization: Bearer " + "A" * 24,
            '{"slack": {"webhook": "https://hooks.slack.com/'
            'services/T0/B0/' + "A" * 24 + '"}}',
            "bearer_token: x\n",
            '{"mcpServers": {"x": {"env": '
            '{"SLACK_BOT_TOKEN": "x"}}}}',
            '{"env": {"DISCORD_TOKEN": "x"}}',
            '{"a": {"b": {"passwd": "x"}}}'):
        assert validate(doc, _templates() + [
            ("grok-connector.json", bad_content)]), bad_content
    # Template shape normalization (S21-R): bare str name
    # references fail closed unresolved, known and unknown
    # names same criterion; non-canonical shapes return a
    # structured error, never a bare TypeError or a pass.
    for bad_shape in ("comms.env.example",
                      {"name": "comms.env.example"}, None, 42,
                      [["comms.env.example"]], [None], [42],
                      ["grok-connector.json"],
                      ("grok-connector.json",),
                      ["a.md", "b.md"], [("grok-connector.json",)],
                      [("grok-connector.json", 42)],
                      {"grok-connector.json": "content"}):
        shape_errors = validate(doc, bad_shape)
        assert shape_errors, bad_shape
        assert any("template" in e for e in shape_errors), \
            (bad_shape, shape_errors)
    assert validate(doc, [("grok-connector.json", "ok")]) == []
