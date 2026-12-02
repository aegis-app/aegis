# ============================================================
# 📝 Log — Aegis ファミリー標準ログ出力
# ============================================================
"""Operational logging in the Aegis family standard format.

📌 形式は Aegis 系共通仕様（COMMON-SPEC §6、2026-12-02）に従う:
  ``2026-12-02 14:19:33 JST [WARN] [a2s] 本文``
- 時刻は JST の壁時計表記（UTC の ISO は運用時に読みにくいため）
- レベルは INFO / WARN / ERROR（Python の WARNING は WARN に寄せる）
- ソースタグは発生元のコンポーネント／モジュール名
- エラーは原因チェーン（``__cause__`` / ``__context__``）を最大 4 段まで
  `` ← `` でつなぎ、後段には例外クラス名（エラーコード相当）を含める
- ログに秘密情報（トークン等）を出さない

⚠️ ここで扱うのは運用ログだけである。ブリーフィング・通知本文・履歴
などの利用者向け出力（print でそのまま見せるもの）と、FileNotifier が
書く通知履歴ファイルはログではないため、従来どおり変更しない。

参照実装: aegis-bot ``src/log.ts`` / A.A.S ハブ ``src/util.ts`` の
``formatLogLine`` / ``describeError`` と同一の意味論にする。
"""
from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta, timezone

try:  # 🕐 JST（tzdata が無い環境では固定 +09:00 へフォールバックする）
    from zoneinfo import ZoneInfo

    JST = ZoneInfo("Asia/Tokyo")
except Exception:  # pragma: no cover - tzdata 不在環境向け
    JST = timezone(timedelta(hours=9), name="JST")

# 📝 標準レベルへの寄せ方（WARNING は WARN と表記する）
_LEVEL_ALIASES = {"WARNING": "WARN", "CRITICAL": "ERROR"}


def _normalize_level(level: str) -> str:
    lv = str(level or "INFO").upper()
    return _LEVEL_ALIASES.get(lv, lv)


def format_log_time(when: datetime | None = None) -> str:
    """時刻を JST 壁時計表記にする（例: 2026-12-02 14:19:33 JST）。
    時刻付き datetime は JST へ変換し、naive な datetime は JST の
    壁時計としてそのまま整形する。"""
    dt = when or datetime.now(JST)
    if dt.tzinfo is not None:
        dt = dt.astimezone(JST)
    return dt.strftime("%Y-%m-%d %H:%M:%S") + " JST"


def format_log_line(level: str, source: str, message: str,
                    when: datetime | None = None) -> str:
    """1 行分のログ文字列を組み立てる。"""
    tag = f" [{source}]" if source else ""
    return f"{format_log_time(when)} [{_normalize_level(level)}]{tag} {message}"


def describe_error(err: BaseException | object) -> str:
    """エラーを原因チェーンまで 1 行に展開する。

    ``__cause__`` を優先し、明示的な原因が無く文脈が抑制されていない
    場合は ``__context__`` をたどる。最大 4 段。先頭以外は例外クラス名
    を前置する（参照実装の ``describeError`` と同じ作法）。例:
      ``fetch failed ← ConnectTimeoutError: Connect Timeout Error``
    """
    parts: list[str] = []
    seen: set[int] = set()
    cur = err
    for _ in range(4):
        if cur is None or id(cur) in seen:
            break
        seen.add(id(cur))
        if isinstance(cur, BaseException):
            name = type(cur).__name__
            text = str(cur) or name
            if parts and name and name != "Exception" and not text.startswith(name):
                text = f"{name}: {text}"
            code = getattr(cur, "code", None)
            if isinstance(code, str) and code and code not in text:
                text += f" ({code})"
            parts.append(text)
            if cur.__cause__ is not None:
                cur = cur.__cause__
            elif cur.__suppress_context__:
                cur = None
            else:
                cur = cur.__context__
        else:
            parts.append(str(cur))
            break
    return " ← ".join(parts)


class FamilyLogFormatter(logging.Formatter):
    """標準ライブラリ logging 用のファミリー標準 Formatter。

    ソースタグはロガー名、レベルは INFO / WARN / ERROR に寄せ、
    例外は traceback ではなく原因チェーンの 1 行表記で付ける。
    """

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if record.exc_info and record.exc_info[1] is not None:
            chain = describe_error(record.exc_info[1])
            if chain and chain not in message:
                message = f"{message} ← {chain}" if message else chain
        when = datetime.fromtimestamp(record.created, JST)
        return format_log_line(record.levelname, record.name, message, when=when)


# ------------------------------------------------------------
# 📝 レベル別出力（INFO は標準出力、WARN / ERROR は標準エラー出力。
# 参照実装の console.log / console.warn / console.error に対応）
# ------------------------------------------------------------
def log_info(source: str, message: str) -> None:
    print(format_log_line("INFO", source, message), flush=True)


def log_warn(source: str, message: str) -> None:
    print(format_log_line("WARN", source, message), file=sys.stderr, flush=True)


def log_error(source: str, message: str) -> None:
    print(format_log_line("ERROR", source, message), file=sys.stderr, flush=True)
