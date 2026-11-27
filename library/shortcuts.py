"""貸借PCの隠しログアウトを開くショートカットキー（システム設定で変更できる）。

保存する形は「Ctrl+Shift+Alt+L」のように「+」でつないだキー（最大4つ）。
ブラウザ側（templates/lender_base.html・manager/site_setting.html）も同じ形で読み書きする。

ルール（自由に決められるよう、最低限にしている）:
    1. Ctrl・Shift・Alt を使う場合 … それと一緒に、英字・数字・F1〜F12 のキーを1つ（例: Ctrl+Alt+K）
    2. F1〜F12 は単独でもよい（例: F9）
    3. 英字だけの場合 … 3つ以上を同時に押す（例: M+O+Y）。順番は関係ないのでアルファベット順で保存する。
       2つ以下だと普通の文字入力で偶然押されやすいので不可。数字はバーコードリーダーが送るので不可
    - ブラウザが先に処理してしまい、ページでは止められない組み合わせは使えない
"""
from django.core.exceptions import ValidationError

DEFAULT_LENDER_LOGOUT_SHORTCUT = "Ctrl+Shift+Alt+L"

MAX_KEYS = 4                 # 設定画面の入力枠の数
MIN_LETTER_ONLY_KEYS = 3     # 英字だけで決めるときに必要な数

MODIFIERS = ("Ctrl", "Shift", "Alt")
LETTER_KEYS = [chr(c) for c in range(ord("A"), ord("Z") + 1)]
DIGIT_KEYS = [str(d) for d in range(10)]
FUNCTION_KEYS = [f"F{n}" for n in range(1, 13)]
MAIN_KEYS = LETTER_KEYS + DIGIT_KEYS + FUNCTION_KEYS

# ブラウザやWindowsが先に処理して、ページでは止められない組み合わせ
RESERVED = {
    "Ctrl+N", "Ctrl+Shift+N",  # 新しいウィンドウ・シークレットウィンドウ
    "Ctrl+T", "Ctrl+Shift+T",  # 新しいタブ・閉じたタブを開く
    "Ctrl+W", "Ctrl+Shift+W",  # タブ・ウィンドウを閉じる
    "Ctrl+Shift+Q",            # ブラウザを終了
    "Alt+F4",                  # ウィンドウを閉じる
}


def normalize_shortcut(raw):
    """入力を保存する形（例: Ctrl+Alt+K、M+O+Y）にそろえて返す。使えない組み合わせなら ValidationError。"""
    parts = [p.strip() for p in (raw or "").replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValidationError("ショートカットキーを入力してください。")
    if len(parts) > MAX_KEYS:
        raise ValidationError(f"キーは{MAX_KEYS}つまでにしてください。")

    names = []
    for part in parts:
        modifier = next((m for m in MODIFIERS if m.lower() == part.lower()), None)
        name = modifier or part.upper()
        if name not in MODIFIERS and name not in MAIN_KEYS:
            raise ValidationError("使えるキーは Ctrl・Shift・Alt・英字（A〜Z）・数字（0〜9）・F1〜F12 です。")
        if name in names:
            raise ValidationError("同じキーが2回入っています。")
        names.append(name)

    mods = [m for m in MODIFIERS if m in names]
    keys = [n for n in names if n not in MODIFIERS]
    if not keys:
        raise ValidationError("Ctrl・Shift・Alt だけでは設定できません。英字・数字・F1〜F12 のキーも入れてください。")

    if mods:
        if len(keys) > 1:
            raise ValidationError("Ctrl・Shift・Alt を使うときは、ほかのキーは1つだけにしてください。")
        value = "+".join(mods + keys)
    elif len(keys) == 1 and keys[0] in FUNCTION_KEYS:
        value = keys[0]
    elif all(k in LETTER_KEYS for k in keys) and len(keys) >= MIN_LETTER_ONLY_KEYS:
        value = "+".join(sorted(keys))  # 同時に押すので順番は関係ない
    else:
        raise ValidationError(
            f"Ctrl・Shift・Alt を使わない場合は、英字を{MIN_LETTER_ONLY_KEYS}つ以上同時に押す組み合わせか、"
            "F1〜F12 を1つにしてください。"
        )

    if value in RESERVED:
        raise ValidationError(f"{value} はブラウザが先に使ってしまうため設定できません。別の組み合わせにしてください。")
    return value


def validate_shortcut(value):
    """モデルのバリデーター。保存されている形そのままで正しいかを確かめる。"""
    if normalize_shortcut(value) != value:
        raise ValidationError("ショートカットキーの形式が正しくありません。")
