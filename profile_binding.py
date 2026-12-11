"""Host the observed official email/mobile binding dialogs, without reimplementing them."""
from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

BINDING_SAVED = 'official_binding_saved'
FIELDS = {'bound_mobile': 'mobileNO', 'bound_email': 'email'}
COMMON_PATHS = frozenset({'/Setting/CanVerifyByWX', '/Setting/ValidateStorePassword'})
MOBILE_PATHS = frozenset({'/Setting/GetOldVerifyCodeForUpdateMobileNO',
                          '/Setting/GetVerifyCodeForUpdateMobileNO',
                          '/Setting/UpdateMobileNOWithVerifyCode'})
EMAIL_PATHS = frozenset({'/Setting/GetOldVerifyCodeForUpdateEmail',
                         '/Setting/GetVerifyCodeForUpdateEmail',
                         '/Setting/UpdateEmailWithVerifyCode'})


def allowed_write(origin: str, url: str, method: str, edit_type: str) -> bool:
    """Allow only the original dialog's observed requests on this account origin."""
    if method.upper() in {'GET', 'HEAD'}:
        return True
    parsed = urlsplit(url)
    if method.upper() != 'POST' or parsed.scheme + '://' + parsed.netloc != origin:
        return False
    paths = COMMON_PATHS | MOBILE_PATHS
    if edit_type == 'email':  # Official email dialog can verify identity by old mobile.
        paths |= EMAIL_PATHS
        paths -= {'/Setting/UpdateMobileNOWithVerifyCode', '/Setting/GetVerifyCodeForUpdateMobileNO'}
    elif edit_type != 'mobileNO':
        return False
    return parsed.path in paths


def allowed_navigation(origin: str, url: str, edit_type: str) -> bool:
    """Permit the original same-origin WeChat return URL, not other admin pages."""
    parsed = urlsplit(url)
    if parsed.scheme + '://' + parsed.netloc != origin or parsed.path != '/Setting/Info':
        return False
    types = parse_qs(parsed.query).get('editType', [])
    return not types or types == [edit_type]


# Observe success; preserve the official validation, field visibility, callbacks,
# countdown, captcha, WX return handling and save payload unchanged.
BINDING_SCRIPT = r'''(() => {
    if (window.__pospalDesktopBinding) return;
    if (!window.pospal || !window.jQuery || !window.editWithValidate ||
        typeof editWithValidate.firstStep !== 'function' ||
        !document.getElementById('validateAuthDiv') ||
        !document.getElementById('updateWithValidateDiv')) throw Error('unsupported');
    const target = __TARGET__;
    const state = window.__pospalDesktopBinding = {phase: 'editing', pending: false};
    const ajax = pospal.ajax;
    const savePath = target === 'email' ? '/Setting/UpdateEmailWithVerifyCode' : '/Setting/UpdateMobileNOWithVerifyCode';
    pospal.ajax = function (options) {
        const url = new URL(options.url, location.href);
        if (url.origin !== location.origin || url.pathname !== savePath) return ajax.apply(this, arguments);
        if (state.pending || state.phase === 'saved' || state.phase === 'uncertain') return false;
        const forwarded = Object.assign({}, options);
        const success = options.success, error = options.error, complete = options.complete;
        state.pending = true;
        forwarded.success = function (result) {
            // Only a genuine successful response to the official save is terminal.
            if (result && result.successed === true) state.phase = 'saved';
            if (success) return success.apply(this, arguments);
        };
        forwarded.error = function () {
            state.phase = 'uncertain';
            if (error) return error.apply(this, arguments);
        };
        forwarded.complete = function () {
            state.pending = false;
            if (complete) return complete.apply(this, arguments);
        };
        try { return ajax.call(this, forwarded); }
        catch (error) { state.phase = 'uncertain'; state.pending = false; throw error; }
    };
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape') {
            event.preventDefault(); event.stopImmediatePropagation();
            if (state.phase !== 'saved') state.phase = state.pending ? 'uncertain' : 'cancelled';
        }
    }, true);
    const cover = document.createElement('div');
    cover.style.cssText = 'position:fixed;inset:0;background:#f5f7fa;z-index:100';
    document.body.appendChild(cover);
    const style = document.createElement('style');
    style.textContent = `
        body {min-width:0!important;overflow:auto!important;}
        #validateAuthDiv,#updateWithValidateDiv,#successedDiv {
            z-index:102!important;max-width:calc(100vw - 32px)!important;
            max-height:calc(100vh - 32px)!important;overflow:auto;
        }
        #popupBg {z-index:101!important;}
    `;
    document.head.appendChild(style);
    // Install cancel handlers without replacing the original buttons' behavior.
    for (const id of ['validateAuthDiv', 'updateWithValidateDiv', 'successedDiv']) {
        const modal = document.getElementById(id);
        if (!modal) continue;
        const close = modal.querySelector('.popupClose');
        if (close) close.addEventListener('click', () => {
            if (state.phase !== 'saved') state.phase = state.pending ? 'uncertain' : 'cancelled';
        });
    }
    // An official WX return may already have opened the correct stage in init().
    if (editWithValidate.orignalEditType !== target) editWithValidate.firstStep(target);
})()'''


def binding_script(edit_type: str) -> str:
    """Return glue only; no field values, OTPs, secrets, captcha proof or fake data."""
    if edit_type not in FIELDS.values():
        raise ValueError('不支持的绑定资料类型')
    return BINDING_SCRIPT.replace('__TARGET__', json.dumps(edit_type))
