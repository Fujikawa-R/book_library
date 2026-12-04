/*
 * パスワード入力欄に「表示／非表示」ボタン（目のアイコン）を付ける。
 *
 * このファイルを読み込んだページの input[type="password"] すべてに自動で付く。
 * 付けたくない欄には data-no-toggle を付ける（例: 貸借PCの QR 読み取り欄）。
 * すでに自前のボタンがある欄（.input-group・.password-input-wrapper の中）には付けない。
 * 見た目もここで入れるので、CSS ファイルの追加は要らない。
 */
(function () {
    "use strict";

    var EYE =
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
        'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
        '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"></path>' +
        '<circle cx="12" cy="12" r="3"></circle></svg>';
    // 表示中は斜線の入った目
    var EYE_OFF =
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
        'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
        '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"></path>' +
        '<circle cx="12" cy="12" r="3"></circle><path d="M3 3l18 18"></path></svg>';

    var CSS =
        ".pw-toggle-wrap{position:relative;display:block;width:100%}" +
        ".pw-toggle-wrap>input{width:100%;padding-right:48px!important}" +
        ".pw-toggle-btn{position:absolute;top:50%;right:6px;transform:translateY(-50%);" +
        "display:flex;align-items:center;justify-content:center;width:36px;height:36px;" +
        "padding:0;border:none;border-radius:8px;background:transparent;color:#64748b;cursor:pointer}" +
        ".pw-toggle-btn:hover{background:rgba(100,116,139,.12);color:#334155}" +
        ".pw-toggle-btn:focus-visible{outline:2px solid #2563eb;outline-offset:1px}" +
        ".pw-toggle-btn svg{width:20px;height:20px}" +
        ".pw-toggle-btn[aria-pressed='true']{color:#2563eb}" +
        // Bootstrap の「入力欄が赤いときだけ下のエラー文を出す」が、包んだ後も効くようにする
        ".pw-toggle-wrap:has(.is-invalid)~.invalid-feedback{display:block}";

    function addStyle() {
        if (document.getElementById("pw-toggle-style")) return;
        var style = document.createElement("style");
        style.id = "pw-toggle-style";
        style.textContent = CSS;
        document.head.appendChild(style);
    }

    function setState(input, button, visible) {
        input.type = visible ? "text" : "password";
        button.innerHTML = visible ? EYE_OFF : EYE;
        button.setAttribute("aria-pressed", String(visible));
        button.setAttribute("aria-label", visible ? "パスワードを隠す" : "パスワードを表示");
        button.title = visible ? "パスワードを隠す" : "パスワードを表示";
    }

    function attach(input) {
        if (input.dataset.pwToggle === "1" || input.hasAttribute("data-no-toggle")) return;
        if (input.closest(".input-group, .password-input-wrapper, .pw-toggle-wrap")) return;
        input.dataset.pwToggle = "1";

        var wrap = document.createElement("span");
        wrap.className = "pw-toggle-wrap";
        input.parentNode.insertBefore(wrap, input);
        wrap.appendChild(input);

        var button = document.createElement("button");
        button.type = "button";  // フォームを送信しないように
        button.className = "pw-toggle-btn";
        wrap.appendChild(button);
        setState(input, button, false);

        button.addEventListener("click", function () {
            setState(input, button, input.type === "password");
            input.focus();
        });

        // 送信するときは隠した状態に戻す（ブラウザにパスワードとして保存してもらうため）
        if (input.form) {
            input.form.addEventListener("submit", function () {
                setState(input, button, false);
            });
        }
        // モーダル（貸借PCのログアウトなど）を閉じたら隠した状態に戻す
        var modal = input.closest(".modal");
        if (modal) {
            modal.addEventListener("hidden.bs.modal", function () {
                setState(input, button, false);
            });
        }
    }

    function init() {
        addStyle();
        document.querySelectorAll('input[type="password"]').forEach(attach);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
