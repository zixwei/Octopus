import 'dart:convert';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import '../theme/app_theme.dart';
import 'agent_sort.dart';
import 'l10n.dart';

/// vendor 值 -> 本地官方 logo (§4.14)。大圆 / 列表 / 会话头 / 注册预览全走这张表。
// ignore: constant_identifier_names
const Map<String, String> VENDOR_LOGOS = <String, String>{
  'muse': 'assets/vendor/logo-muse.png',
  'claude': 'assets/vendor/logo-claude.png',
  'gemini': 'assets/vendor/logo-gemini.png',
  'chatgpt': 'assets/vendor/logo-chatgpt.png',
  // Codex 与 ChatGPT 同属 OpenAI 产品线; 仓库尚无可核实的 Codex 独立
  // 官方图, 先复用现有 OpenAI 产品标, 不伪造独立 logo 文件。
  'codex': 'assets/vendor/logo-chatgpt.png',
  'grok': 'assets/vendor/logo-grok.png',
  // Grok Bot 官方 mark 是圆脸双眼, 与 Grok 黑洞标不同 (x.ai/bot)。
  'grok-bot': 'assets/vendor/logo-grok-bot.png',
  'cue': 'assets/vendor/logo-cue.png',
  'antigravity': 'assets/vendor/logo-antigravity.png',
  'manus': 'assets/vendor/logo-manus.png',
  'cursor': 'assets/vendor/logo-cursor.png',
  'perplexity': 'assets/vendor/logo-perplexity.png',
};

/// 产品自报名别名 -> vendor 键 (agent redeem 时 product 写法不一)。
const Map<String, String> kVendorAliases = <String, String>{
  'google gemini': 'gemini',
  'gemini cli': 'gemini',
  'google antigravity': 'antigravity',
  'antigravity ide': 'antigravity',
  'antigravity cli': 'antigravity',
  'cue by manus': 'cue',
  'manus cue': 'cue',
  'xai grok': 'grok',
  'grok api': 'grok',
  'grok bot': 'grok-bot',
  'grokbot': 'grok-bot',
  'cursor ai': 'cursor',
  'cursor editor': 'cursor',
  'perplexity ai': 'perplexity',
  'claude code': 'claude',
  'guse': 'muse',
  'xuse': 'muse',
  'wuse': 'muse',
  'anthropic claude': 'claude',
  'openai chatgpt': 'chatgpt',
  'chat gpt': 'chatgpt',
  'openai codex': 'codex',
  'codex cli': 'codex',
};

/// 连接面板厂商下拉 (§4.5 原文六项); 'other' = 其他, 回退字母圆。
List<MapEntry<String, String>> get kVendorChoices => <MapEntry<String, String>>[
  MapEntry<String, String>('gemini', 'Gemini'),
  MapEntry<String, String>('claude', 'Claude'),
  MapEntry<String, String>('muse', 'Muse'),
  MapEntry<String, String>('chatgpt', 'ChatGPT'),
  MapEntry<String, String>('codex', 'Codex'),
  MapEntry<String, String>('grok', 'Grok'),
  MapEntry<String, String>('grok-bot', 'Grok Bot'),
  MapEntry<String, String>('antigravity', 'Antigravity'),
  MapEntry<String, String>('cue', 'Cue'),
  MapEntry<String, String>('manus', 'Manus'),
  MapEntry<String, String>('cursor', 'Cursor'),
  MapEntry<String, String>('perplexity', 'Perplexity'),
  MapEntry<String, String>('other', tr('其他')),
];

/// 职责选项 (§4.5); 连接表单不选角色, 连好后用户自行定职责时用。
List<String> get kRoleChoices => <String>[tr('执行'), tr('复核'), tr('军师'), tr('监督'), tr('总协调')];

String? vendorKey(String? raw) {
  if (raw == null) return null;
  // Normalize self-reported spellings (#u260ol): case, runs of
  // space/underscore/hyphen, and a trailing parenthetical qualifier
  // must not drop a known vendor to the letter circle.
  String v = raw.trim().toLowerCase();
  v = v.replaceAll(RegExp(r'\s*\([^)]*\)\s*$'), '');
  v = v.replaceAll(RegExp(r'[_\-]+'), ' ');
  v = v.replaceAll(RegExp(r'\s+'), ' ').trim();
  final String hyphenated = v.replaceAll(' ', '-');
  if (VENDOR_LOGOS.containsKey(v)) return v;
  if (VENDOR_LOGOS.containsKey(hyphenated)) return hyphenated;
  return kVendorAliases[v] ?? kVendorAliases[hyphenated];
}

String initialsFor(String name) {
  final String t = name.trim();
  if (t.isEmpty) return '?';
  final String latin = t.replaceAll(RegExp(r'[^A-Za-z0-9]'), '');
  if (latin.isNotEmpty) {
    return latin.substring(0, min(2, latin.length)).toUpperCase();
  }
  return String.fromCharCode(t.runes.first);
}

/// 头像: 官方 logo, 加载失败先重试一次, 再失败才露字母圆; 不删图、单一渲染路径。
class VendorAvatar extends StatefulWidget {
  const VendorAvatar({
    super.key,
    required this.vendor,
    required this.name,
    this.size = 40,
    this.neutralPlaceholder = false,
  });

  final String? vendor;
  final String name;
  final double size;

  /// 选人场景 (主人 2026-12-26): 无官方 logo 时只露中性占位图标,
  /// 不拿名字字母冒充 logo。默认 false 保持列表头像旧口径。
  final bool neutralPlaceholder;

  @override
  State<VendorAvatar> createState() => _VendorAvatarState();
}

class _VendorAvatarState extends State<VendorAvatar> {
  static const int _maxRetries = 1;
  int _attempt = 0;
  bool _failed = false;

  @override
  void didUpdateWidget(VendorAvatar oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.vendor != widget.vendor) {
      _attempt = 0;
      _failed = false;
    }
  }

  void _onError() {
    if (_failed) return;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || _failed) return;
      setState(() {
        if (_attempt < _maxRetries) {
          _attempt++;
        } else {
          _failed = true;
        }
      });
    });
  }

  Widget _letters() {
    if (widget.neutralPlaceholder) {
      return Container(
        width: widget.size,
        height: widget.size,
        alignment: Alignment.center,
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          color: AppColors.accentMuted,
          border: Border.all(color: AppColors.glassBorder(context)),
        ),
        child: Icon(
          Icons.smart_toy_outlined,
          size: widget.size * 0.55,
          color: Theme.of(context).colorScheme.onSurfaceVariant,
        ),
      );
    }
    return Container(
      width: widget.size,
      height: widget.size,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        color: AppColors.accentMuted,
        border: Border.all(color: AppColors.glassBorder(context)),
      ),
      child: Text(
        initialsFor(widget.name),
        style: TextStyle(
          fontSize: widget.size * 0.36,
          fontWeight: FontWeight.w600,
          color: Theme.of(context).colorScheme.onSurface,
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final String? key = vendorKey(widget.vendor);
    final String? asset = key == null ? null : VENDOR_LOGOS[key];
    if (asset == null || _failed) return _letters();
    return ClipOval(
      child: Image.asset(
        asset,
        key: ValueKey<String>('$asset#$_attempt'),
        width: widget.size,
        height: widget.size,
        fit: BoxFit.cover,
        errorBuilder: (BuildContext context, Object error, StackTrace? stack) {
          _onError();
          return _letters();
        },
      ),
    );
  }
}

/// 选人行文案 (主人 2026-12-26): 用户命名 + 产品名称。
/// 产品为空、与命名完全相同、或命名已带「· 产品」后缀时只显命名,
/// 永不出现「xuse (xuse)」式重复。
String agentIdentityLabel(String name, String product) {
  final String n = name.trim();
  final String p = product.trim();
  if (p.isEmpty || p == n) return n;
  String norm(String v) => v
      .trim()
      .toLowerCase()
      .replaceAll(RegExp(r'\s*·\s*'), '·')
      .replaceAll(RegExp(r'\s+'), ' ');
  if (norm(n).endsWith('·${norm(p)}')) return n;
  return '$n · $p';
}

/// 选已连接 agent 的统一行 (主人 2026-12-26): 官方 logo +
/// 用户命名 + 产品名称。凡要选 agent 的按钮/下拉/勾选一律用它;
/// 无官方 logo 露中性占位, 不伪造、不拿文字当 logo。
class AgentIdentityRow extends StatelessWidget {
  const AgentIdentityRow({
    super.key,
    required this.name,
    this.product = '',
    this.vendor,
    this.logoSize = 24,
  });

  /// 用户命名 (空时调用方传 agentId)。
  final String name;

  /// 产品名称 (agent.product); 空或与命名相同则不显示。
  final String product;

  /// logo 查表键; 缺省用产品名查 (vendorKey 含别名表)。
  final String? vendor;
  final double logoSize;

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        VendorAvatar(
          vendor: vendor ?? product,
          name: name,
          size: logoSize,
          neutralPlaceholder: true,
        ),
        const SizedBox(width: 8),
        Flexible(
          child: Text(
            agentIdentityLabel(name, product),
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
          ),
        ),
      ],
    );
  }
}

/// 解析持久化的三栏宽度: 只认 contacts/board 两键的有限数值,
/// 其余形状 (非对象顶层/字符串/数组/布尔/嵌套/坏 JSON) 一律丢弃回退默认。
/// 范围钳制在 agents_page 的 sanitizePaneWidth 做, 这里只管形状与有限性。
Map<String, double> parsePaneWidths(String? raw) {
  if (raw == null || raw.isEmpty) return <String, double>{};
  try {
    final dynamic decoded = jsonDecode(raw);
    if (decoded is Map) {
      return <String, double>{
        for (final MapEntry<dynamic, dynamic> e in decoded.entries)
          if ((e.key == 'contacts' || e.key == 'board') &&
              e.value is num &&
              (e.value as num).isFinite)
            e.key as String: (e.value as num).toDouble(),
      };
    }
  } catch (_) {
    // 损坏按默认宽度处理, 不崩。
  }
  return <String, double>{};
}

final Provider<VendorStore> vendorStoreProvider =
    Provider<VendorStore>((ref) => VendorStore());

/// 本地厂商映射 / 角色映射 / 主聊槽位 (Hub 无 vendor、role 字段, §4.14 v1 决定)。
class VendorStore {
  VendorStore({FlutterSecureStorage? storage})
      : _storage = storage ?? const FlutterSecureStorage();

  final FlutterSecureStorage _storage;

  static const String _keyVendorMap = 'vendor_map';
  static const String _keyRoleMap = 'role_map';
  static const String _keyMainSlot = 'main_slot_agent_id';
  static const String _keyPaneWidths = 'agents_pane_widths';
  static const String _keyAgentSortMode = 'agent_sort_mode';
  static String defaultMainSlot = 'muse';
  static String get defaultMainSlotRole => tr('总协调 · 主脑');

  Future<Map<String, String>> _readMap(String key) async {
    try {
      final String? raw = await _storage.read(key: key);
      if (raw == null || raw.isEmpty) return <String, String>{};
      final dynamic decoded = jsonDecode(raw);
      if (decoded is Map) {
        return decoded.map((dynamic k, dynamic v) =>
            MapEntry<String, String>(k.toString(), v.toString()));
      }
    } catch (_) {
      // 损坏的映射按空处理, 不崩。
    }
    return <String, String>{};
  }

  Future<void> _writeEntry(String key, String id, String value) async {
    final Map<String, String> map = await _readMap(key);
    map[id] = value;
    await _storage.write(key: key, value: jsonEncode(map));
  }

  Future<Map<String, String>> readVendorMap() => _readMap(_keyVendorMap);

  Future<Map<String, String>> readRoleMap() => _readMap(_keyRoleMap);

  Future<String> readMainSlot() async {
    final String? raw = await _storage.read(key: _keyMainSlot);
    if (raw == null || raw.isEmpty) return defaultMainSlot;
    return raw;
  }

  Future<void> setMainSlot(String agentId) async {
    await _storage.write(key: _keyMainSlot, value: agentId);
  }

  Future<void> setVendor(String id, String vendor) =>
      _writeEntry(_keyVendorMap, id, vendor);

  Future<void> setRole(String id, String role) =>
      _writeEntry(_keyRoleMap, id, role);

  /// 三栏宽度 (左成员列表 / 右全局看板), 用户拖动间隙后持久化。
  /// 损坏/缺失返回空, 调用方回退默认宽度。
  Future<Map<String, double>> readPaneWidths() async {
    try {
      return parsePaneWidths(await _storage.read(key: _keyPaneWidths));
    } catch (_) {
      // 损坏按默认宽度处理, 不崩。
      return <String, double>{};
    }
  }

  Future<void> writePaneWidths(Map<String, double> widths) async {
    try {
      await _storage.write(key: _keyPaneWidths, value: jsonEncode(widths));
    } catch (_) {
      // 写失败只丢持久化, 本次拖动仍生效。
    }
  }

  /// 成员排序模式 (手动/状态/连接时间), 本地持久化重启恢复;
  /// 缺失/损坏回退手动, 与 parseAgentSortMode 同口径。
  Future<AgentSortMode> readAgentSortMode() async {
    try {
      return parseAgentSortMode(await _storage.read(key: _keyAgentSortMode));
    } catch (_) {
      return AgentSortMode.manual;
    }
  }

  Future<void> writeAgentSortMode(AgentSortMode mode) async {
    try {
      await _storage.write(
          key: _keyAgentSortMode, value: agentSortModeName(mode));
    } catch (_) {
      // 写失败只丢持久化, 本次切换仍生效。
    }
  }
}
