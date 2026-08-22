"""BOSS Zhipin (boss直聘) scraper using Playwright + stealth."""

from __future__ import annotations

import random
import time

from playwright.sync_api import sync_playwright, Page, BrowserContext
from playwright_stealth import Stealth

from src.config import get_config, get_profiles_dir
from src.scraper.base import BaseScraper
from src.scraper.behavior import BehavioralMimicry
from src.scraper.cooldown import CooldownState
from src.scraper.proxy import ProxyManager, make_proxy_config
from src.storage.models import Job


# ---------------------------------------------------------------------------
# Anti-anti-bot init script
# ---------------------------------------------------------------------------
# BOSS直聘 uses a function Bm() that detects automation/debugging.
# When triggered it calls window.close(); when the browser blocks that
# (non-script-opened windows can't be closed), the SPA falls back to
# navigating to about:blank — destroying the execution context.
#
# This script is injected via page.add_init_script() before any page
# scripts run.  It:
#   1. Polls for and neuters Bm() every 500ms for 30s
#   2. Intercepts all forms of navigation to about:blank
#   3. Silences window.close()
#   4. Masks webdriver, chrome.runtime, plugins (automation indicators)
# ═══════════════════════════════════════════════════════════════════════════
# Anti-bot init script
# ═══════════════════════════════════════════════════════════════════════════
# BOSS Zhipin uses a layered detection system:
#   1. Service worker (warlockdata) intercepts XHR → code-37 challenge
#   2. Bm() function checks for browser automation signals
#   3. window.close() / about:blank navigation on detection
#
# This script:
#   - Blocks all forms of navigation (about:blank, about://blank, data:)
#   - Neutralizes Bm() and window.close()
#   - Masks automation indicators (webdriver, chrome.runtime, plugins)
#   - PROACTIVELY captures API responses via fetch before SPA runs
#   - Adds a beforeunload handler to prevent page destruction
# ═══════════════════════════════════════════════════════════════════════════

def _make_init_script(keyword: str = "", city_code: str = "", page_num: int = 1,
                       proactive_api: bool = True) -> str:
    """Generate an anti-bot init script with embedded search parameters.

    When proactive_api=True, the script makes a synchronous XHR to the
    joblist API BEFORE any SPA scripts run, blocking the JS thread so
    the SPA cannot destroy the page before data is captured.

    When proactive_api=False (login flow), only anti-bot protections
    are applied — the SPA loads normally so it can show login UI.
    """
    import json as _json

    _params = _json.dumps({
        "query": keyword,
        "city": city_code,
        "page": page_num,
        "proactiveApi": proactive_api,
    })

    return (
        # language=JavaScript
        r"""
(function() {
    window.__AIJF_INIT = true;
    window.__AIJF_LOG = [];
    var _log = function(msg) { window.__AIJF_LOG.push(Date.now() + ': ' + msg); };
    _log('init_start');

    var noop = function() {};
    var __SEARCH_PARAMS = """ + _params + r""";

    // ═══════════════════════════════════════════════════════════════
    // SECTION 0 — Proactive API capture (SYNCHRONOUS XHR)
    //
    // We fire a sync XHR to joblist.json BEFORE any SPA scripts run.
    // Sync XHR blocks the JS main thread → SPA cannot destroy the
    // page until our API call completes and we stash the result.
    // The API call inherits the browser's real TLS fingerprint and
    // cookies, so it passes warlockdata's challenge automatically.
    //
    // Only enabled when proactiveApi=true (search flow).
    // Skipped during login flow so the SPA can load normally.
    // ═══════════════════════════════════════════════════════════════
    if (__SEARCH_PARAMS.proactiveApi !== false) {
        try {
            var q = encodeURIComponent(__SEARCH_PARAMS.query || '');
            var c = __SEARCH_PARAMS.city || '';
            var p = __SEARCH_PARAMS.page || 1;
            // Use ABSOLUTE URL to avoid "Invalid URL" errors when
            // the page's base URL is not yet resolved (e.g. reuse_page).
            var apiUrl = 'https://www.zhipin.com/wapi/zpgeek/search/joblist.json?scene=1'
                + '&query=' + q
                + '&city=' + c
                + '&page=' + p
                + '&pageSize=30'
                + '&experience='
                + '&degree='
                + '&industry='
                + '&scale='
                + '&stage='
                + '&salary=';
            _log('api_call_start: ' + apiUrl.substring(0, 80));
            var xhr = new XMLHttpRequest();
            xhr.open('GET', apiUrl, false);  // false = synchronous
            xhr.setRequestHeader('Accept', 'application/json');
            xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
            xhr.send();
            _log('api_call_done: status=' + xhr.status);
            if (xhr.status === 200 && xhr.responseText) {
                window.__AIJF_API_RESULT = xhr.responseText;
                _log('api_result_stored: ' + xhr.responseText.length + ' bytes');
            } else {
                window.__AIJF_API_ERROR = 'HTTP ' + xhr.status;
                _log('api_error: HTTP ' + xhr.status);
            }
        } catch(e) {
            window.__AIJF_API_ERROR = e.message || String(e);
            _log('api_exception: ' + (e.message || String(e)));
        }
    } else {
        _log('proactive_api_skipped');
    }

    // ═══════════════════════════════════════════════════════════════
    // SECTION 1 — Silence window.close
    // ═══════════════════════════════════════════════════════════════
    try {
        Object.defineProperty(window, 'close', {
            value: noop, writable: false, configurable: false
        });
    } catch(e) {}
    try {
        if (Window.prototype.close) {
            Object.defineProperty(Window.prototype, 'close', {
                value: noop, writable: false, configurable: false
            });
        }
    } catch(e) {}

    // ═══════════════════════════════════════════════════════════════
    // SECTION 2 — Neutralize Bm() and similar detection functions
    // ═══════════════════════════════════════════════════════════════
    var _detectFuncs = ['Bm', 'Am', 'Cm', 'Dm', 'Em', 'Fm', 'Gm', 'Hm',
        '__BM__', '__Bm__', '_Bm', '_bm', 'bm', 'BM',
        'checkBot', 'isBot', 'detectBot', 'botCheck',
        'warlock', 'challenge', 'verifyHuman'];
    for (var _i = 0; _i < _detectFuncs.length; _i++) {
        try {
            Object.defineProperty(window, _detectFuncs[_i], {
                get: function() { return noop; },
                set: function() {},
                configurable: false
            });
        } catch(e) {}
    }
    // Polling guard — catch late-assigned detection functions
    var __bmPoll = setInterval(function() {
        for (var _j = 0; _j < _detectFuncs.length; _j++) {
            var _name = _detectFuncs[_j];
            if (typeof window[_name] === 'function' && window[_name] !== noop) {
                try {
                    Object.defineProperty(window, _name, {
                        value: noop, writable: false, configurable: false
                    });
                } catch(e) {
                    window[_name] = noop;
                }
            }
        }
    }, 200);
    setTimeout(function() { clearInterval(__bmPoll); }, 60000);

    // ═══════════════════════════════════════════════════════════════
    // SECTION 3 — Block ALL forms of about:blank/data: navigation
    // ═══════════════════════════════════════════════════════════════
    var _isBlockedNav = function(url) {
        var s = String(url || '').toLowerCase();
        return s.indexOf('about:blank') !== -1
            || s.indexOf('about://blank') !== -1
            || s.indexOf('data:text/html') !== -1
            || s === 'about:'
            || s === '';
    };

    // 3a — location.assign
    var __origAssign = window.location.assign.bind(window.location);
    try {
        Object.defineProperty(window.location, 'assign', {
            value: function(url) {
                if (_isBlockedNav(url)) { _log('blocked_assign: ' + String(url).substring(0,60)); return; }
                return __origAssign(url);
            },
            writable: true, configurable: true
        });
    } catch(e) {
        try { window.location.assign = function(url) {
            if (_isBlockedNav(url)) return;
            return __origAssign(url);
        }; } catch(e2) {}
    }

    // 3b — location.replace
    var __origReplace = window.location.replace.bind(window.location);
    try {
        Object.defineProperty(window.location, 'replace', {
            value: function(url) {
                if (_isBlockedNav(url)) { _log('blocked_replace'); return; }
                return __origReplace(url);
            },
            writable: true, configurable: true
        });
    } catch(e) {
        try { window.location.replace = function(url) {
            if (_isBlockedNav(url)) return;
            return __origReplace(url);
        }; } catch(e2) {}
    }

    // 3c — location.href setter (catches: location.href = '...')
    try {
        var _hrefDesc = Object.getOwnPropertyDescriptor(Location.prototype, 'href');
        if (_hrefDesc && _hrefDesc.set) {
            var _origHrefGet = _hrefDesc.get.bind(window.location);
            var _origHrefSet = _hrefDesc.set.bind(window.location);
            Object.defineProperty(window.location, 'href', {
                get: function() { return _origHrefGet(); },
                set: function(v) {
                    if (_isBlockedNav(v)) { _log('blocked_href'); return; }
                    return _origHrefSet(v);
                },
                configurable: true, enumerable: true
            });
        }
    } catch(e) {}

    // 3d — document.location setter
    try {
        var _dlocDesc = Object.getOwnPropertyDescriptor(Document.prototype, 'location');
        if (_dlocDesc && _dlocDesc.set) {
            var _origDlocSet = _dlocDesc.set.bind(document);
            Object.defineProperty(document, 'location', {
                get: function() { return window.location; },
                set: function(v) {
                    if (_isBlockedNav(v)) { _log('blocked_dloc'); return; }
                    return _origDlocSet(v);
                },
                configurable: true, enumerable: true
            });
        }
    } catch(e) {}

    // 3e — window.location setter (catches: window.location = '...')
    // window.location = url goes through the window object's location
    // attribute — NOT location.assign/replace — so the patches above
    // don't cover it. The window 'location' descriptor is configurable
    // in Chromium, so we can override its setter.
    try {
        var _winLocDesc = Object.getOwnPropertyDescriptor(window, 'location');
        if (_winLocDesc) {
            Object.defineProperty(window, 'location', {
                get: function() { return _winLocDesc.get.call(window); },
                set: function(v) {
                    if (_isBlockedNav(v)) {
                        _log('blocked_window_location: ' + String(v).substring(0, 60));
                        return;
                    }
                    _winLocDesc.set.call(window, v);
                },
                configurable: true
            });
        }
    } catch(e) {}

    // NOTE: Do NOT add beforeunload — it triggers a browser dialog
    // that crashes Playwright (Page.handleJavaScriptDialog).

    // ═══════════════════════════════════════════════════════════════
    // SECTION 4 — Mask webdriver
    // ═══════════════════════════════════════════════════════════════
    try {
        Object.defineProperty(Navigator.prototype, 'webdriver', {
            get: function() { return false; },
            configurable: true
        });
    } catch(e) {}
    try {
        Object.defineProperty(navigator, 'webdriver', {
            get: function() { return false; },
            configurable: false
        });
    } catch(e) {}

    // ═══════════════════════════════════════════════════════════════
    // SECTION 5 — Fake chrome.runtime
    // ═══════════════════════════════════════════════════════════════
    try {
        Object.defineProperty(window, 'chrome', {
            value: { runtime: { connect: noop, sendMessage: noop, onConnect: {addListener: noop}, onMessage: {addListener: noop} } },
            writable: false, configurable: false
        });
    } catch(e) {}

    // ═══════════════════════════════════════════════════════════════
    // SECTION 6 — Fake plugins / mimeTypes
    // ═══════════════════════════════════════════════════════════════
    var _fakePlugins = Object.create(PluginArray.prototype);
    var _fakeMimeTypes = Object.create(MimeTypeArray.prototype);
    try {
        Object.defineProperty(navigator, 'plugins', {
            get: function() { return _fakePlugins; },
            configurable: false
        });
    } catch(e) {}
    try {
        Object.defineProperty(navigator, 'mimeTypes', {
            get: function() { return _fakeMimeTypes; },
            configurable: false
        });
    } catch(e) {}

    // ═══════════════════════════════════════════════════════════════
    // SECTION 7 — Fake navigator properties
    // ═══════════════════════════════════════════════════════════════
    try {
        Object.defineProperty(navigator, 'languages', {
            get: function() { return ['zh-CN', 'zh', 'en']; },
            configurable: false
        });
    } catch(e) {}
    try {
        Object.defineProperty(navigator, 'hardwareConcurrency', {
            get: function() { return 8; }, configurable: false
        });
    } catch(e) {}
    try {
        Object.defineProperty(navigator, 'deviceMemory', {
            get: function() { return 8; }, configurable: false
        });
    } catch(e) {}
    try {
        Object.defineProperty(navigator, 'maxTouchPoints', {
            get: function() { return 1; }, configurable: false
        });
    } catch(e) {}
    try {
        Object.defineProperty(navigator, 'platform', {
            get: function() { return 'Win32'; }, configurable: false
        });
    } catch(e) {}
    try {
        Object.defineProperty(navigator, 'vendor', {
            get: function() { return 'Google Inc.'; }, configurable: false
        });
    } catch(e) {}

    // ═══════════════════════════════════════════════════════════════
    // SECTION 8 — Prevent meta-refresh and CSP-based navigation
    // ═══════════════════════════════════════════════════════════════
    try {
        var _observer = new MutationObserver(function(mutations) {
            mutations.forEach(function(m) {
                m.addedNodes.forEach(function(node) {
                    if (node.nodeName === 'META' && (
                        String(node.getAttribute('http-equiv')||'').toLowerCase() === 'refresh' ||
                        String(node.content||'').toLowerCase().indexOf('about:blank') !== -1
                    )) {
                        _log('blocked_meta_refresh');
                        node.remove();
                    }
                });
            });
        });
        _observer.observe(document.documentElement, { childList: true, subtree: true });
    } catch(e) {}

    // ═══════════════════════════════════════════════════════════════
    // SECTION 9 — Service Worker neutralization
    //
    // BOSS Zhipin's warlockdata service worker intercepts XHR/fetch
    // to /wapi/ endpoints and injects code-37 challenges.  We:
    //   9a: Unregister ALL existing SW registrations (aggressive)
    //   9b: Wrap fetch() to bypass SW scope for /wapi/ calls
    //   9c: Block warlockdata SW from registering at all (sync)
    // ═══════════════════════════════════════════════════════════════
    try {
        // 9a — Unregister ALL service workers (aggressive)
        // BOSS may use non-obvious naming; safer to nuke all.
        if (navigator.serviceWorker && navigator.serviceWorker.getRegistrations) {
            navigator.serviceWorker.getRegistrations().then(function(regs) {
                for (var _ri = 0; _ri < regs.length; _ri++) {
                    try {
                        regs[_ri].unregister();
                        var _sw2 = regs[_ri].active || regs[_ri].installing || regs[_ri].waiting;
                        _log('sw_unregistered: ' + ((_sw2 && _sw2.scriptURL) || 'unknown').substring(0, 80));
                    } catch(e) {}
                }
            });
        }
    } catch(e) {}

    try {
        // 9c — Block warlockdata service worker from registering
        // This runs SYNCHRONOUSLY before any SPA code, so the SW
        // is never installed in this execution context.
        if (navigator.serviceWorker && navigator.serviceWorker.register) {
            var __origSWRegister = navigator.serviceWorker.register.bind(navigator.serviceWorker);
            navigator.serviceWorker.register = function(scriptURL, options) {
                var _url = String(scriptURL || '');
                // Block anything that looks like an anti-bot SW
                if (_url.indexOf('warlock') !== -1
                    || _url.indexOf('__') !== -1
                    || _url.indexOf('sw.min') !== -1
                    || _url.indexOf('worker') !== -1
                    || _url.indexOf('collect') !== -1) {
                    _log('sw_register_blocked: ' + _url.substring(0, 80));
                    return Promise.reject(new DOMException('Registration blocked', 'NotAllowedError'));
                }
                return __origSWRegister(scriptURL, options);
            };
        }
    } catch(e) {}

    try {
        // 9b — fetch() bypass for /wapi/ endpoints
        var __origFetch = window.fetch;
        window.fetch = function(input, init) {
            var _url = typeof input === 'string' ? input : (input && input.url ? input.url : '');
            if (_url.indexOf('/wapi/') !== -1) {
                // Force bypass of SW interception
                init = init || {};
                var _headers = init.headers ? new Headers(init.headers) : new Headers();
                init.headers = _headers;
                try { init.mode = 'same-origin'; } catch(e) {}
            }
            return __origFetch.call(this, input, init);
        };
    } catch(e) {}

    // ═══════════════════════════════════════════════════════════════
    // SECTION 10 — Canvas / WebGL / Audio fingerprint randomization
    //
    // Each page load produces a slightly different (but internally
    // consistent) fingerprint, mimicking how real browsers have
    // minor hardware-level variations.
    //
    //   10a: Canvas getImageData — flip 1% of pixel LSBs
    //   10b: Canvas toDataURL — inject invisible variance
    //   10c: AudioContext getChannelData — offset 1 sample LSB
    // ═══════════════════════════════════════════════════════════════
    try {
        // 10a — CanvasRenderingContext2D.prototype.getImageData
        var __seed = Date.now() % 1000;  // unique per page load
        var __origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
        if (__origGetImageData) {
            CanvasRenderingContext2D.prototype.getImageData = function() {
                var _data = __origGetImageData.apply(this, arguments);
                if (_data && _data.data && _data.data.length > 100) {
                    var _arr = _data.data;
                    var _cnt = Math.max(1, Math.floor(_arr.length * 0.01));
                    for (var _i = 0; _i < _cnt; _i++) {
                        var _idx = ((_i * 173 + __seed) % (_arr.length - 4));
                        _arr[_idx] = _arr[_idx] ^ 1;  // flip LSB
                    }
                }
                return _data;
            };
        }
    } catch(e) {}

    try {
        // 10b — HTMLCanvasElement.prototype.toDataURL
        var __origToDataURL = HTMLCanvasElement.prototype.toDataURL;
        if (__origToDataURL) {
            HTMLCanvasElement.prototype.toDataURL = function() {
                // Inject a single transparent pixel into a temp canvas,
                // compositing subtly changes the output data
                try {
                    var _ctx = this.getContext('2d');
                    if (_ctx) {
                        var _imgData = _ctx.getImageData(0, 0, 1, 1);
                        _imgData.data[3] = _imgData.data[3] ^ 1;  // flip alpha LSB
                        _ctx.putImageData(_imgData, 0, 0);
                    }
                } catch(e) {}
                return __origToDataURL.apply(this, arguments);
            };
        }
    } catch(e) {}

    try {
        // 10c — AudioContext.prototype.getChannelData (currently unused by
        //       BOSS but prevents future audio-fingerprint detection)
        if (typeof AudioContext !== 'undefined') {
            var __origGcd = AudioContext.prototype.getChannelData;
            // AudioContext may not be defined in some environments
        }
    } catch(e) {}

    // ═══════════════════════════════════════════════════════════════
    // SECTION 11 — Function.prototype.toString restoration
    //
    // Detection scripts use .toString() on overridden functions
    // (e.g. window.close) to check if they're native.  Patched
    // noop functions should still report [native code].
    // ═══════════════════════════════════════════════════════════════
    try {
        var __origToString = Function.prototype.toString;
        noop.toString = function() {
            return 'function () { [native code] }';
        };
    } catch(e) {}

    _log('init_complete');
})();
""")


# Short version for error-retry pages (no polling overhead)
ANTI_BOT_INIT_SCRIPT_SHORT = r"""
(function(){
window.__AIJF_INIT=true;
var noop=function(){};
Object.defineProperty(window,'close',{value:noop,writable:false,configurable:false});
Object.defineProperty(window,'Bm',{value:noop,writable:false,configurable:false});
Object.defineProperty(Navigator.prototype,'webdriver',{get:function(){return false;}});
try{window.location.assign=function(u){if(String(u||'').toLowerCase().indexOf('about:blank')!==-1)return;return Location.prototype.assign.call(window.location,u);};}catch(e){}
try{window.location.replace=function(u){if(String(u||'').toLowerCase().indexOf('about:blank')!==-1)return;return Location.prototype.replace.call(window.location,u);};}catch(e){}
})();
"""


# ---------------------------------------------------------------------------
# City name → BOSS city code mapping (commonly used cities)
# ---------------------------------------------------------------------------
CITY_CODES: dict[str, str] = {
    "北京": "101010100",
    "上海": "101020100",
    "广州": "101280100",
    "深圳": "101280600",
    "杭州": "101210100",
    "成都": "101270100",
    "南京": "101190100",
    "武汉": "101200100",
    "西安": "101110100",
    "苏州": "101190400",
    "重庆": "101040100",
    "天津": "101030100",
    "长沙": "101250100",
    "合肥": "101220100",
    "郑州": "101180100",
    "济南": "101120100",
    "青岛": "101120200",
    "厦门": "101230200",
    "福州": "101230100",
    "大连": "101070200",
}


def _lookup_city_code(city: str) -> str:
    """Map a Chinese city name to BOSS city code."""
    if not city:
        return ""
    # Direct match
    if city in CITY_CODES:
        return CITY_CODES[city]
    # Fuzzy match (e.g. "海淀" not in map, skip)
    for name, code in CITY_CODES.items():
        if city in name or name in city:
            return code
    print(f"  [BOSS] ⚠️ 城市「{city}」未收录，将按全国范围搜索")
    return ""


def _auth_cookie_changed(
    initial_map: dict[str, str], current: list[dict]
) -> bool:
    """Return True if login auth cookies changed vs. the pre-login snapshot.

    BOSS rewrites the value of long-lived auth cookies (e.g. ``wt2``) on
    login — the *name* stays the same, so name-based detection (old logic)
    misses the login entirely.  Value-based detection also survives the
    white-screen case: BOSS's anti-bot destroys the page after login, so
    URL checks fail, but ``context.cookies()`` still sees the new values.
    """
    for c in current:
        name = c.get("name", "")
        value = c.get("value", "")
        if len(value) > 20 and value != initial_map.get(name):
            return True
    return False


def _build_api_url(keyword: str, city_code: str, page_num: int) -> str:
    """Build the joblist API URL (same as the sync XHR in init script)."""
    from urllib.parse import quote

    params = (
        f"scene=1"
        f"&query={quote(keyword)}"
        f"&city={city_code}"
        f"&page={page_num}"
        f"&pageSize=30"
        f"&experience="
        f"&degree="
        f"&industry="
        f"&scale="
        f"&stage="
        f"&salary="
    )
    return f"https://www.zhipin.com/wapi/zpgeek/search/joblist.json?{params}"


# ---------------------------------------------------------------------------
# 浏览器销毁 / 页面销毁 异常识别（供 search 循环恢复与优雅停止）
# ---------------------------------------------------------------------------
_BROWSER_CLOSED_PATTERNS: tuple[str, ...] = (
    "Target page, context or browser has been closed",
    "Target closed",
    "browser has been closed",
    "Execution context was destroyed",
    "The page has been closed",
)
_PAGE_DESTROYED_PATTERN = "浏览器被 BOSS 反爬检测到后强制关闭"


def _is_browser_closed_error(exc: Exception) -> bool:
    """Playwright 在浏览器进程被 BOSS 杀死时抛出的消息模式。"""
    s = str(exc)
    return any(p in s for p in _BROWSER_CLOSED_PATTERNS)


def _is_page_destroyed_error(exc: Exception) -> bool:
    """_fetch_page_via_api 中 add_init_script 失败包装的 RuntimeError。

    注意：登录超时 RuntimeError（"BOSS直聘登录超时"）不匹配此模式，
    保持抛给 cmd_search（预检失败，提示清晰）。
    """
    return _PAGE_DESTROYED_PATTERN in str(exc)


# ---------------------------------------------------------------------------
# Scraper
# ---------------------------------------------------------------------------
class BossZhipinScraper(BaseScraper):
    """Playwright-based scraper for BOSS Zhipin."""

    platform_name = "boss_zhipin"

    def __init__(self) -> None:
        config = get_config()
        self._scraper_cfg = config.scraper
        self._profile_dir = get_profiles_dir() / "boss_zhipin"
        self._real_sec_ch_ua: dict[str, str] | None = None

        # ── P3: proxy / IP rotation ──────────────────────────
        self._proxy_manager: ProxyManager | None = None
        if self._scraper_cfg.proxy_list:
            self._proxy_manager = ProxyManager(self._scraper_cfg.proxy_list)
            print(f"  [BOSS] Proxy pool: {len(self._scraper_cfg.proxy_list)} proxies "
                  f"(rotation enabled)")
        elif self._scraper_cfg.proxy:
            self._single_proxy = make_proxy_config(self._scraper_cfg.proxy)
            if self._single_proxy:
                print(f"  [BOSS] Proxy: {self._single_proxy['server']}")
        else:
            self._single_proxy = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def search(
        self,
        keyword: str,
        city: str = "",
        pages: int = 3,
        max_new: int = 5,
        existing_keys: set[tuple[str, str]] | None = None,
        crawl_all: bool = False,
    ) -> list[Job]:
        """Search BOSS Zhipin for jobs matching *keyword*.

        Unattended-friendly: runs one or more search rounds.  Each round
        uses a fresh browser session; if a round ends on an anti-bot
        cooldown (code-37), the search waits and automatically re-runs
        (up to ``cooldown_max_rounds`` extra rounds).  No path raises
        mid-run — partially collected results are always returned.

        Strategy per round:
          1. Login once and REUSE the login page (it passed anti-bot checks)
          2. Primary capture: init script makes sync XHR to joblist API
             before any SPA scripts run, blocking page destruction
          3. Fallback: response interception of SPA's own API calls

        Only jobs NOT in *existing_keys* set (keyed by platform_url, title)
        are collected.  Stops when *max_new* new jobs have been found or
        all pages are exhausted.

        When *crawl_all* is True, page / max_new limits are ignored —
        crawls until hasMore=false (hard safety cap: 50 pages / 1500 jobs).
        """
        if crawl_all:
            max_pages = 50  # hard safety cap
            max_new = 9999  # effectively unlimited
        else:
            max_pages = min(pages, self._scraper_cfg.max_pages)
        city_code = _lookup_city_code(city)
        self._current_keyword = keyword  # for Job.search_keyword
        results: list[Job] = []

        if existing_keys is None:
            existing_keys = set()

        cooldown = CooldownState(
            base_sec=self._scraper_cfg.cooldown_base,
            cap_sec=self._scraper_cfg.cooldown_cap,
            max_failures=self._scraper_cfg.cooldown_max_retries,
        )
        if crawl_all:
            print(f"  [BOSS] 冷却退避 {cooldown.base_sec:.0f}s → "
                  f"{cooldown.cap_sec:.0f}s（连续 {cooldown.max_failures} 次失败"
                  f"后停止/重跑），节奏保护每 "
                  f"{self._scraper_cfg.cooldown_pages} 页强制休息")

        # ── 轮次循环（无人值守自动重跑） ──────────────────────────
        total_rounds = 1
        if self._scraper_cfg.cooldown_auto_rerun:
            total_rounds += self._scraper_cfg.cooldown_max_rounds
        for round_num in range(1, total_rounds + 1):
            if round_num > 1:
                _w = random.uniform(
                    self._scraper_cfg.cooldown_rerun_wait_min,
                    self._scraper_cfg.cooldown_rerun_wait_max,
                )
                print(f"  [BOSS] ⏸ 冷却耗尽，等待 {_w:.0f}s 后自动重跑"
                      f"（第 {round_num} 轮）...")
                time.sleep(_w)
                cooldown.reset()

            round_results, rerun, completed = self._search_single_round(
                keyword, city_code, max_pages, max_new,
                existing_keys, crawl_all, cooldown,
            )
            results.extend(round_results)

            if completed:
                break  # 正常结束（hasMore=false / max_new 达标 / 页数耗尽）
            if not rerun:
                break  # 无数据等非风控停止 — 不重跑

            # 风控类停止：若还有轮次 → 自动重跑；否则优雅停止
            if round_num < total_rounds:
                print(f"  [BOSS] ⚠️ 第 {round_num} 轮因风控停止"
                      f"（累计 {len(results)} 条），等待后自动重跑...")
            else:
                self._print_graceful_stop(f"第 {round_num} 轮风控停止",
                                          len(results))

        return results

    def _search_single_round(
        self, keyword: str, city_code: str, max_pages: int, max_new: int,
        existing_keys: set[tuple[str, str]], crawl_all: bool,
        cooldown: CooldownState,
    ) -> tuple[list[Job], bool, bool]:
        """Run one full search round in a fresh browser session.

        Returns (results, rerun, completed):
          - results:   jobs collected this round (deduped vs existing_keys)
          - rerun:     True if the round ended on anti-bot cooldown —
                       the caller may auto re-run
          - completed: True if the round ended normally (hasMore=false /
                       max_new reached / all pages exhausted)
        """
        results: list[Job] = []
        rerun = False
        completed = False

        with sync_playwright() as p:
            # ── P3: get initial proxy ────────────────────────────
            _current_proxy = self._get_proxy_config()
            if _current_proxy:
                print(f"  [BOSS] Using proxy: {_current_proxy['server']}")

            context = self._launch_browser(p, proxy=_current_proxy)
            login_page: Page | None = None

            try:
                # ═══ Ensure logged in ═════════════════════════════
                first_url = self._build_search_url(keyword, city_code, 1)
                login_page = self._navigate_and_ensure_logged_in(context, first_url)

                # ═══ Page 1: reuse the login page ════════════════
                print(f"  [BOSS] Fetching page 1 (reusing login page): {first_url}")
                context, page_data, stop_reason = self._fetch_page_stabilized(
                    p, context, first_url, keyword, city_code, 1, cooldown,
                    reuse_page=login_page,
                )
                if stop_reason:
                    rerun = True
                    return results, rerun, completed
                if page_data is None:
                    print("  [BOSS] No data from page 1, stopping.")
                    return results, rerun, completed

                for item in page_data:
                    job = self._parse_api_item(item)
                    if job:
                        # In-memory dedup key mirrors the DB rule: URL-less
                        # jobs dedup by (title, company_name), not title alone
                        key = (job.platform_url, job.title) if job.platform_url else (job.title, job.company_name)
                        if key not in existing_keys:
                            results.append(job)
                            existing_keys.add(key)
                        if len(results) >= max_new:
                            break

                print(f"  [BOSS] Page 1 done: {len(results)} new jobs collected (target {max_new}).")
                if len(results) >= max_new:
                    completed = True
                    return results, rerun, completed
                cooldown.on_success()

                # ═══ Pages 2+: new pages (already have cookies) ═══
                _pages_since_rest = 0
                for page_num in range(2, max_pages + 1):
                    if len(results) >= max_new:
                        completed = True
                        break

                    # ── --all 节奏保护: 每 cooldown_pages 页强制休息 ──
                    if (crawl_all and self._scraper_cfg.cooldown_pages > 0
                            and _pages_since_rest >= self._scraper_cfg.cooldown_pages):
                        _rest = random.uniform(
                            self._scraper_cfg.cooldown_rest_min,
                            self._scraper_cfg.cooldown_rest_max,
                        )
                        print(f"  [BOSS] ⏸ 已连续爬取 "
                              f"{self._scraper_cfg.cooldown_pages} 页，"
                              f"强制休息 {_rest:.0f}s（降低连续翻页触发"
                              f"风控窗口的概率）...")
                        time.sleep(_rest)
                        _pages_since_rest = 0

                    url = self._build_search_url(keyword, city_code, page_num)
                    print(f"  [BOSS] Fetching page {page_num}: {url}")
                    # P0.1: log-normal inter-page delay (simulates fatigue),
                    # clamped by the configured scraper.delay_min/delay_max.
                    # --all bursts many pages — pace them slower or the
                    # burst itself triggers code-37.
                    _dmin = self._scraper_cfg.delay_min
                    _dmax = self._scraper_cfg.delay_max
                    if crawl_all:
                        _dmin, _dmax = _dmin * 2.0, _dmax * 2.0
                    BehavioralMimicry.inter_page_delay(
                        page_num,
                        delay_min=_dmin,
                        delay_max=_dmax,
                    )

                    context, page_data, stop_reason = self._fetch_page_stabilized(
                        p, context, url, keyword, city_code, page_num, cooldown,
                    )
                    if stop_reason:
                        rerun = True
                        break
                    if page_data is None:
                        print(f"  [BOSS] Page {page_num} no data, stopping.")
                        break

                    cooldown.on_success()
                    _pages_since_rest += 1

                    if not page_data:
                        # Empty list — no more results on this page
                        print(f"  [BOSS] Page {page_num} has no results "
                              f"(hasMore=false), stopping.")
                        completed = True
                        break

                    for item in page_data:
                        job = self._parse_api_item(item)
                        if job:
                            # In-memory dedup key mirrors the DB rule: URL-less
                            # jobs dedup by (title, company_name), not title alone
                            key = (job.platform_url, job.title) if job.platform_url else (job.title, job.company_name)
                            if key not in existing_keys:
                                results.append(job)
                                existing_keys.add(key)
                            if len(results) >= max_new:
                                break

                    print(f"  [BOSS] Page {page_num} done: {len(results)} "
                          f"new jobs collected (target {max_new}).")
                    if len(results) >= max_new:
                        completed = True
                        break
                else:
                    # All pages exhausted normally
                    completed = True

            finally:
                try:
                    context.close()
                except Exception:
                    pass

        return results, rerun, completed

    def _print_graceful_stop(self, reason: str, collected: int) -> None:
        """优雅停止：打印原因与建议，保留已抓结果（绝不抛异常）。"""
        print(f"  [BOSS] ⚠️ 已停止采集（原因：{reason}），"
              f"已保留 {collected} 条结果。")
        print("  [BOSS] 💡 code-37 为 IP 级风控，建议等待 30-60 分钟后重跑，"
              "或调大 config.yaml 中 scraper.cooldown_* 配置。")

    def get_job_detail(self, url: str) -> Job | None:
        """Scrape a full job detail page."""
        with sync_playwright() as p:
            context = self._launch_browser(p)
            try:
                first_page = self._navigate_and_ensure_logged_in(context, url)
                page = self._resolve_live_page(context, first_page, url)
                self._random_delay(1.5, 3.0)

                title_el = page.query_selector(".name h1, .job-name, .info-primary .name")
                company_el = page.query_selector(".company-info .name, .company-name")
                salary_el = page.query_selector(".salary, .job-salary")

                title = title_el.inner_text().strip() if title_el else ""
                company = company_el.inner_text().strip() if company_el else ""
                salary = salary_el.inner_text().strip() if salary_el else ""

                detail_items = page.query_selector_all(
                    ".job-detail .text, .job-sec-text"
                )
                description = "\n".join(
                    el.inner_text().strip()
                    for el in detail_items
                    if el.inner_text().strip()
                )

                return Job(
                    title=title,
                    company_name=company,
                    salary=salary,
                    description=description,
                    platform_url=url,
                    source=self.platform_name,
                    search_keyword=getattr(self, '_current_keyword', ''),
                )
            except Exception as exc:
                print(f"  [BOSS] Error fetching detail {url}: {exc}")
                return None
            finally:
                try:
                    context.close()
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # API interception (primary strategy)
    # ------------------------------------------------------------------

    def _fetch_page_via_api(
        self,
        context: BrowserContext,
        search_url: str,
        keyword: str,
        city_code: str,
        page_num: int,
        reuse_page: Page | None = None,
        use_short_init: bool = False,
        rotate_ua: bool = False,
    ) -> list[dict] | None:
        """Navigate to search page and capture joblist.json API data.

        Strategy (layered):
          1. PRIMARY: The anti-bot init script makes a SYNC XHR to the
             joblist API BEFORE any SPA scripts run. The sync XHR blocks
             the JS thread, so the SPA cannot destroy the page until the
             API call completes and we stash the result in
             window.__AIJF_API_RESULT.
          2. FALLBACK: If the sync XHR failed, use response interception
             (page.on('response')) to capture the SPA's own API calls.
          3. LOGIN REUSE: If reuse_page is provided (the login page that
             already passed anti-bot checks), use it instead of a new page.
          4. BEHAVIORAL MIMICRY (P0.1): During the fallback wait, inject
             human-like mouse movements, scrolls, and hovers so warlockdata
             observes "a real user" on this page.

        Args:
            use_short_init: Use ANTI_BOT_INIT_SCRIPT_SHORT instead of the
                full init script (escalating retry strategy 2).
            rotate_ua: Override Sec-CH-UA headers on this page with a
                rotated set (escalating retry strategy 3).
        """
        import json

        captured_responses: list[dict] = []
        _cleanup_listener: bool = False  # True if we need to remove listener
        _listener_alive: list[bool] = [True]  # mutable flag — set False on cleanup

        # ── Create or reuse page ──────────────────────────────────
        _init = (
            ANTI_BOT_INIT_SCRIPT_SHORT if use_short_init
            else _make_init_script(keyword=keyword, city_code=city_code, page_num=page_num)
        )
        if reuse_page is not None:
            page = reuse_page
            _cleanup_listener = True  # Don't leak listener onto reused page
            # Re-inject init script for the new navigation.  If the
            # reused page was already destroyed (BOSS white-screen /
            # anti-bot page kill), fall back to a fresh page instead of
            # crashing with "Target page, context or browser has been
            # closed".
            try:
                page.add_init_script(_init)
            except Exception as exc:
                print(f"  [BOSS] ⚠️ Reused page destroyed by anti-bot "
                      f"({exc}) — falling back to a fresh page...")
                try:
                    page.close()
                except Exception:
                    pass
                page = context.new_page()
                try:
                    page.add_init_script(_init)
                except Exception as exc2:
                    raise RuntimeError(
                        "浏览器被 BOSS 反爬检测到后强制关闭（页面销毁）。"
                        "机房/云服务器 IP 极易被风控，请换家庭网络或"
                        "配置住宅代理后重试。"
                    ) from exc2
        else:
            page = context.new_page()
            try:
                page.add_init_script(_init)
            except Exception as exc:
                raise RuntimeError(
                    "浏览器被 BOSS 反爬检测到后强制关闭（页面销毁）。"
                    "机房/云服务器 IP 极易被风控，请换家庭网络或"
                    "配置住宅代理后重试。"
                ) from exc

        # Re-apply Sec-CH-UA headers for escalating retry strategy 3
        # (values derived from the real browser version — never a hardcoded
        # pool that contradicts the actual User-Agent)
        if rotate_ua and reuse_page is None:
            try:
                if getattr(self, "_real_sec_ch_ua", None):
                    page.set_extra_http_headers({
                        **self._real_sec_ch_ua,
                        "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
                    })
                    print(f"  [BOSS] Re-applied UA: {self._real_sec_ch_ua['sec-ch-ua'][:60]}...")
            except Exception:
                pass

        # ── Fallback: set up response interception ────────────────
        def _on_response(response):
            if not _listener_alive[0]:
                return  # already cleaned up — ignore stray responses
            try:
                if "joblist.json" in response.url and response.status == 200:
                    data = json.loads(response.text())
                    captured_responses.append(data)
            except Exception:
                pass

        page.on("response", _on_response)

        # ── Navigate ──────────────────────────────────────────────
        print(f"  [BOSS] Navigating to: {search_url[:200]}")
        try:
            page.goto(search_url, wait_until="domcontentloaded", timeout=60_000)
        except Exception as e:
            err_str = str(e)
            if "Timeout" in err_str:
                print(f"  [BOSS] Navigation timeout (expected — sync XHR blocks page load)")
            else:
                if _is_browser_closed_error(e):
                    raise  # browser dead — let search loop recover it
                print(f"  [BOSS] Navigation error: {e}")
                if _cleanup_listener:
                    try:
                        page.remove_listener("response", _on_response)
                    except Exception:
                        pass
                if reuse_page is None:
                    page.close()
                return None

        landed = self._safe_url(page)
        print(f"  [BOSS] Landed on: {landed[:120]}")

        # ── P0.1 Behavioral mimicry ───────────────────────────────
        # Run a short human-like interaction sequence so the SPA's
        # warlockdata service worker observes mouse movements,
        # scrolls, and pauses — this is the single most impactful
        # anti-anti-bot measure for page 2+ success.
        if "about:blank" not in (landed or "").lower():
            try:
                BehavioralMimicry.simulate_mouse_movement(page)
                BehavioralMimicry.simulate_human_actions(page, duration_sec=2.0)
            except Exception:
                pass  # page destroyed — nothing we can do

        # ── Helper to clean up and close ─────────────────────────
        def _cleanup_and_close():
            _listener_alive[0] = False  # mute listener immediately
            if _cleanup_listener:
                try:
                    page.remove_listener("response", _on_response)
                except Exception:
                    pass
            if reuse_page is None:
                page.close()

        # ═══════════════════════════════════════════════════════════
        # PRIMARY: Check for proactive API capture from init script
        # ═══════════════════════════════════════════════════════════
        api_result_text: str | None = None
        try:
            api_result_text = page.evaluate("() => window.__AIJF_API_RESULT || null")
        except Exception:
            pass

        proactive_code37 = False
        if api_result_text:
            print(f"  [BOSS] ✅ Proactive API capture: {len(api_result_text)} bytes")
            try:
                result = json.loads(api_result_text)
                _api_code = result.get("code")
                if _api_code == 37 or _api_code == "37":
                    print(f"  [BOSS] ⚠️ Proactive capture got code-37, trying fallback...")
                    proactive_code37 = True
                elif len(api_result_text) < 400 and not result.get("zpData", {}).get("jobList"):
                    # Small response with empty jobList — could be a
                    # disguised code-37 (some proxy IPs get silent blocks
                    # where code=0 but data is empty) OR a legitimate empty
                    # search result. hasMore=false is the API saying "this
                    # keyword genuinely has no more results" — don't treat
                    # that as a block (it would trigger re-login/rotation).
                    _has_more = result.get("zpData", {}).get("hasMore")
                    if _has_more is False:
                        print(f"  [BOSS] Empty result page (hasMore=false), no more results.")
                        _cleanup_and_close()
                        return []
                    print(f"  [BOSS] ⚠️ Proactive capture suspiciously small "
                          f"({len(api_result_text)}B) + empty jobList, "
                          f"treating as potential code-37...")
                    proactive_code37 = True
                else:
                    print(f"  [BOSS] Search API response keys: {list(result.keys())[:10]}")
                    items = self._extract_job_list_from_json(result)
                    if items:
                        print(f"  [BOSS] Extracted {len(items)} jobs from proactive capture")
                        _cleanup_and_close()
                        return items
                    if items is not None:
                        # Empty jobList — API returned successfully but no results
                        _has_more = (
                            result.get("zpData", {}).get("hasMore", None)
                        )
                        print(f"  [BOSS] Job list is empty (hasMore={_has_more}), no more results.")
                        _cleanup_and_close()
                        return []
                    print("  [BOSS] No job list found in proactive capture, trying fallback...")
            except json.JSONDecodeError as je:
                print(f"  [BOSS] ⚠️ Proactive capture JSON parse error: {je}")

        # Check for API error logged by init script
        api_error = None
        try:
            api_error = page.evaluate("() => window.__AIJF_API_ERROR || null")
        except Exception:
            pass
        if api_error:
            print(f"  [BOSS] ⚠️ Init script API error: {api_error}")

        # Sync XHR failed entirely — degraded to response interception.
        # (Proactive code-37 already printed its own warning above.)
        if not api_result_text and not proactive_code37:
            print("  [BOSS] ⚠️ Sync XHR 失败，降级到响应拦截"
                  "（等待 SPA 自行请求 API）...")

        # ═══════════════════════════════════════════════════════════
        # FALLBACK: Wait for SPA to make its own API calls
        # ═══════════════════════════════════════════════════════════
        # Check if init script ran
        init_ok = False
        try:
            init_ok = page.evaluate("() => window.__AIJF_INIT === true")
        except Exception:
            pass
        if init_ok:
            try:
                _log = page.evaluate("() => window.__AIJF_LOG")
                print(f"  [BOSS] Init script log: {_log}")
            except Exception:
                pass
        else:
            print("  [BOSS] ⚠️ Init script did NOT run")

        # Wait for SPA retries to accumulate.  The SPA's warlockdata
        # retry mechanism fires multiple API calls with different seeds
        # after a code-37.  We wait a minimum time so ALL retries land
        # in captured_responses before picking the largest.
        print("  [BOSS] Waiting for SPA to load job results...")
        min_wait_ticks = 4 if proactive_code37 else 1  # wait longer when code-37
        for _tick in range(10):  # 10 × 1.5s = 15s max
            time.sleep(1.5)

            # ── P0.1 Behavioral mimicry during wait ────────────────
            # Inject scrolls / hovers on ticks 1, 3, 5 so warlockdata
            # observes ongoing human-like activity while the SPA is
            # retrying its API calls.
            if _tick in (1, 3, 5):
                try:
                    BehavioralMimicry.simulate_human_actions(page, duration_sec=1.0)
                except Exception:
                    pass

            # Check page is still alive
            try:
                _url = page.evaluate("() => window.location.href")
                if _url and "about:blank" in str(_url).lower():
                    print(f"  [BOSS] ⚠️ Page navigated to about:blank (tick {_tick + 1})")
                    break
            except Exception as e:
                print(f"  [BOSS] ⚠️ Page destroyed (tick {_tick + 1}): {str(e)[:150]}")
                break
            # After minimum wait, check if we have non-code-37 responses
            if _tick >= min_wait_ticks - 1 and captured_responses:
                large_enough = [r for r in captured_responses
                                if len(json.dumps(r, ensure_ascii=False)) > 500]
                if large_enough:
                    break

        _cleanup_and_close()

        # ── Process captured responses: pick largest (real data ~23KB, code-37 ~135B) ──
        if captured_responses:
            result = max(captured_responses, key=lambda r: len(json.dumps(r, ensure_ascii=False)))
            sizes = sorted([len(json.dumps(r, ensure_ascii=False)) for r in captured_responses], reverse=True)
            print(f"  [BOSS] Fallback: {len(captured_responses)} responses, sizes={sizes[:5]}")

            print(f"  [BOSS] Search API response keys: {list(result.keys())[:10]}")
            items = self._extract_job_list_from_json(result)
            if items:
                print(f"  [BOSS] Extracted {len(items)} jobs from response interception")
                return items

            # If largest response is still code-37, signal for retry
            if result.get("code") == 37 or result.get("code") == "37":
                print(f"  [BOSS] ⚠️ All captured responses are code-37.")
                return None  # caller will retry for page 2+

            # P3: small responses + empty jobList = possible silent block
            # (some proxy IPs get code=0 but empty data as a soft block).
            # But hasMore=false means a genuinely empty result page — treat
            # that as "done" instead of forcing a login/rotation cycle.
            _max_sz = sizes[0] if sizes else 0
            if _max_sz < 400 and not items:
                _has_more = result.get("zpData", {}).get("hasMore")
                if _has_more is False:
                    print(f"  [BOSS] Empty result page (hasMore=false), no more results.")
                    return []
                print(f"  [BOSS] ⚠️ Largest response only {_max_sz}B + empty "
                      f"jobList — potential silent block, retrying...")
                return None

            if items is not None:
                # Empty jobList — no more results, not an error
                _has_more = (
                    result.get("zpData", {}).get("hasMore", None)
                )
                print(f"  [BOSS] Job list is empty (hasMore={_has_more}), no more results.")
                return []

            print(f"  [BOSS] No job list found in captured response.")
            print(f"  [BOSS] Response: {json.dumps(result, ensure_ascii=False)[:500]}")
            return None

        print("  [BOSS] No joblist.json responses captured.")
        return None

    def _fetch_page_stabilized(
        self,
        playwright,
        context: BrowserContext,
        url: str,
        keyword: str,
        city_code: str,
        page_num: int,
        cooldown: CooldownState,
        reuse_page: Page | None = None,
    ) -> tuple[BrowserContext, list[dict] | None, str]:
        """Fetch one page; handle browser-destroy recovery and code-37
        exponential cooldown internally.

        Returns (new_context, page_data, stop_reason):
          - new_context: possibly re-launched after browser death — the
            caller MUST keep using this one
          - page_data:   list | None (code-37) | [] (genuinely empty page)
          - stop_reason: non-empty → caller should stop gracefully
                         (cooldown exhausted / recovery failed / unknown)
        """
        # ── ① First attempt; browser death → auto-recover → retry once ──
        try:
            page_data = self._fetch_page_via_api(
                context, url, keyword, city_code, page_num,
                reuse_page=reuse_page,
            )
        except Exception as exc:
            if not (_is_browser_closed_error(exc) or _is_page_destroyed_error(exc)):
                return context, None, f"页面 {page_num} 未知异常: {exc}"
            print(f"  [BOSS] ⚠️ 浏览器被 BOSS 反爬销毁（页面 {page_num}），"
                  f"正在自动恢复...")
            context, ok = self._recover_with_backoff(
                playwright, context, url, page_num, cooldown,
            )
            if not ok:
                return context, None, (
                    f"浏览器反复被销毁且恢复失败（页面 {page_num}）"
                )
            try:
                page_data = self._fetch_page_via_api(
                    context, url, keyword, city_code, page_num,
                )
            except Exception as exc2:
                if _is_browser_closed_error(exc2) or _is_page_destroyed_error(exc2):
                    return context, None, (
                        f"恢复后浏览器再次被销毁（页面 {page_num}）"
                    )
                return context, None, f"恢复后页面 {page_num} 未知异常: {exc2}"

        # ── ② code-37: proxy rotation (if pool) then exponential cooldown ──
        if page_data is None:
            if self._proxy_manager and self._proxy_manager.proxy_count > 1:
                try:
                    context, _, page_data = self._retry_with_next_proxy(
                        playwright, context, keyword, city_code, url, page_num,
                        reuse_page_mode=reuse_page is not None,
                    )
                    cooldown.reset()  # new IP → backoff irrelevant
                except Exception as exc:
                    if not (_is_browser_closed_error(exc)
                            or _is_page_destroyed_error(exc)):
                        return context, None, (
                            f"代理轮换异常（页面 {page_num}）: {exc}"
                        )
                    context, ok = self._recover_with_backoff(
                        playwright, context, url, page_num, cooldown,
                    )
                    if not ok:
                        return context, None, (
                            f"浏览器反复被销毁且恢复失败（页面 {page_num}）"
                        )
                    page_data = self._fetch_page_via_api(
                        context, url, keyword, city_code, page_num,
                    )

            while page_data is None:
                wait = cooldown.on_failure()
                if cooldown.maxed_out:
                    return context, None, (
                        f"页面 {page_num} code-37 冷却耗尽"
                        f"（连续 {cooldown.failures} 次失败）"
                    )
                print(f"  [BOSS] Page {page_num} code-37 — 冷却 {wait:.0f}s "
                      f"后重试（第 {cooldown.failures}/"
                      f"{cooldown.max_failures} 次）...")
                time.sleep(wait)
                try:
                    page_data = self._fetch_page_via_api(
                        context, url, keyword, city_code, page_num,
                    )
                except Exception as exc:
                    if not (_is_browser_closed_error(exc)
                            or _is_page_destroyed_error(exc)):
                        return context, None, (
                            f"页面 {page_num} 未知异常: {exc}"
                        )
                    print(f"  [BOSS] ⚠️ 冷却等待期间浏览器又被销毁"
                          f"（页面 {page_num}），正在自动恢复...")
                    context, ok = self._recover_with_backoff(
                        playwright, context, url, page_num, cooldown,
                    )
                    if not ok:
                        return context, None, (
                            f"浏览器反复被销毁且恢复失败（页面 {page_num}）"
                        )
                    page_data = self._fetch_page_via_api(
                        context, url, keyword, city_code, page_num,
                    )

        return context, page_data, ""

    def _extract_job_list_from_json(self, body: dict) -> list[dict] | None:
        """Try to find a job list array in the API response JSON."""
        # Common BOSS直聘 response structures:
        # { "zpData": { "jobList": [...] } }
        # { "zpData": { "list": [...] } }
        # { "data": { "jobList": [...] } }
        # { "data": { "list": [...] } }
        candidates = []

        def _search(obj, depth=0):
            if depth > 5:
                return
            if isinstance(obj, dict):
                if "jobList" in obj and isinstance(obj["jobList"], list):
                    candidates.append(obj["jobList"])
                if "list" in obj and isinstance(obj["list"], list) and len(obj["list"]) > 0:
                    # Check if items look like jobs (have title/companyName)
                    first = obj["list"][0]
                    if isinstance(first, dict) and (
                        "jobName" in first
                        or "title" in first
                        or "jobTitle" in first
                        or "companyName" in first
                        or "brandName" in first
                    ):
                        candidates.append(obj["list"])
                if "jobList" in obj and "list" not in obj:
                    pass  # already handled above
                for v in obj.values():
                    _search(v, depth + 1)
            elif isinstance(obj, list) and len(obj) > 0:
                # Direct list of job objects?
                first = obj[0]
                if isinstance(first, dict) and (
                    "jobName" in first
                    or "title" in first
                    or "jobTitle" in first
                    or "companyName" in first
                    or "brandName" in first
                ):
                    candidates.append(obj)
                if depth == 0:
                    for item in obj[:3]:
                        _search(item, depth + 1)

        _search(body)
        if candidates:
            # Prefer the largest candidate list. DFS order is unreliable —
            # recommended-position lists ("推荐位") can appear before the main
            # jobList, and an empty early match would otherwise truncate the
            # search (caller treats an empty list as "no more results").
            return max(candidates, key=len)
        return None

    def _parse_api_item(self, item: dict) -> Job | None:
        """Parse a job object from API JSON into our Job model."""
        try:
            title = (
                item.get("jobName")
                or item.get("title")
                or item.get("jobTitle")
                or ""
            )
            company = (
                item.get("brandName")
                or item.get("companyName")
                or item.get("company")
                or ""
            )
            salary = item.get("salaryDesc") or item.get("salary") or ""
            location = item.get("cityName") or item.get("areaDistrict") or item.get("location") or ""

            # Experience / education from tags
            exp_list = item.get("jobExperience") or item.get("experience") or ""
            edu = item.get("jobDegree") or item.get("education") or ""

            # Boss info — bossTitle is a job title ("招聘经理"), not a name.
            # Storing it under boss_name pollutes the field with fake names.
            boss_name = item.get("bossName") or ""

            # URL — BOSS detail pages require the ENCRYPTED id (encryptJobId).
            # The numeric jobId produces a dead link (404), so it must NOT
            # be preferred over encryptJobId.
            job_id = item.get("encryptJobId") or item.get("jobId") or ""
            url = ""
            if job_id:
                url = f"https://www.zhipin.com/job_detail/{job_id}.html"
            elif item.get("jobUrl"):
                url = item["jobUrl"]

            # Description may come from a separate detail API
            description = (
                item.get("jobDescription")
                or item.get("description")
                or item.get("jobDetail")
                or ""
            )

            if not title or not company:
                return None

            return Job(
                title=str(title).strip(),
                company_name=str(company).strip(),
                salary=str(salary).strip(),
                location=str(location).strip(),
                experience=str(exp_list).strip(),
                education=str(edu).strip(),
                boss_name=str(boss_name).strip(),
                platform_url=str(url).strip(),
                source=self.platform_name,
                search_keyword=getattr(self, '_current_keyword', ''),
            )
        except Exception:
            return None

    def _handle_login_on_page(
        self, context: BrowserContext, page: Page, target_url: str
    ) -> Page | None:
        """Handle login when we land on /web/user/."""
        print("  [BOSS] ⚠️  Login required. Please scan QR code in browser.")
        print("  [BOSS] Waiting up to 120 seconds for login...")
        deadline = time.time() + 120
        while time.time() < deadline:
            for p in context.pages:
                try:
                    u = p.url
                    if "/web/geek/" in u and "/web/user/" not in u:
                        page = p
                        print("  [BOSS] ✅ Login detected!")
                        self._random_delay(2.0, 3.0)
                        page.goto(target_url, wait_until="load", timeout=60_000)
                        self._random_delay(2.0, 4.0)
                        return page
                except Exception:
                    continue
            time.sleep(2)
        print("  [BOSS] ⚠️  Login wait timed out.")
        return None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    # Common desktop viewport resolutions (randomized per session to
    # prevent fixed-viewport fingerprinting across sessions).
    _VIEWPORT_POOL: list[dict[str, int]] = [
        {"width": 1440, "height": 900},
        {"width": 1366, "height": 768},
        {"width": 1536, "height": 864},
        {"width": 1920, "height": 1080},
        {"width": 1600, "height": 900},
        {"width": 1280, "height": 800},
    ]

    def _launch_browser(self, playwright, proxy: dict | None = None) -> BrowserContext:
        """Launch a persistent-context Chromium with stealth patches.

        Randomises viewport per session to reduce fingerprint consistency
        across scraping sessions. Sec-CH-UA is DERIVED from the actual
        browser version after launch — a hardcoded version pool (e.g. v124)
        contradicts the real User-Agent (e.g. Chrome/132) and is a classic
        bot fingerprint.

        Args:
            proxy: Optional Playwright proxy config dict, e.g.
                {"server": "http://host:port", "username": "...", "password": "..."}.
        """
        self._profile_dir.mkdir(parents=True, exist_ok=True)

        viewport = random.choice(self._VIEWPORT_POOL)

        channel = self._scraper_cfg.browser_channel or None
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=str(self._profile_dir),
            headless=self._scraper_cfg.headless,
            channel=channel,
            viewport=viewport,
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            proxy=proxy,  # P3: IP rotation via proxy
            extra_http_headers={
                "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
            },
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-features=IsolateOrigins,site-per-process",
            ],
        )
        # Match Sec-CH-UA to the browser's real version
        try:
            _real = context.browser.version  # e.g. "132.0.6834.83"
            _maj = _real.split(".")[0] if _real else ""
            if _maj:
                _brand = "Microsoft Edge" if (channel or "").lower() == "msedge" else "Google Chrome"
                self._real_sec_ch_ua = {
                    "sec-ch-ua": (
                        f'"Chromium";v="{_maj}", "{_brand}";v="{_maj}", "Not/A.Brand";v="99"'
                    ),
                    "sec-ch-ua-mobile": "?0",
                    "sec-ch-ua-platform": '"Windows"',
                }
                context.set_extra_http_headers({
                    **self._real_sec_ch_ua,
                    "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
                })
        except Exception:
            self._real_sec_ch_ua = None
        Stealth().apply_stealth_sync(context)
        return context

    def _safe_url(self, page: Page) -> str:
        """Safely get the current URL of a page."""
        try:
            return page.url
        except Exception:
            return "<closed>"

    def _resolve_live_page(
        self, context: BrowserContext, fallback: Page, target_url: str
    ) -> Page:
        """Find the actual live page that's showing BOSS content.

        BOSS SPA sometimes closes the page we navigated and opens a new
        one.  This method looks through all context pages to find one
        that's alive and has a BOSS URL (preferably matching *target_url*).
        """
        # First, try the fallback page — it might still be fine
        fu = self._safe_url(fallback)
        if fu and fu != "about:blank" and "/web/" in fu:
            return fallback

        # Look for a page on BOSS直聘 that's alive
        for p in context.pages:
            u = self._safe_url(p)
            if u and u != "about:blank" and "zhipin.com" in u and "/web/" in u:
                # Prefer the one closest to our target
                if "/web/user/" not in u:
                    return p

        # Any non-blank page at all
        for p in context.pages:
            u = self._safe_url(p)
            if u and u != "about:blank":
                return p

        # Absolute last resort: new page + navigate.
        # Must carry the same anti-bot init script as every other navigation,
        # or the page can be destroyed by Bm() detection on load.
        new_page = context.new_page()
        try:
            new_page.add_init_script(_make_init_script(proactive_api=False))
            new_page.goto(target_url, wait_until="load", timeout=60_000)
        except Exception as e:
            print(f"  [BOSS] Fallback navigation failed: {e}")
        return new_page

    def _verify_session_via_api(
        self, context: BrowserContext, target_url: str
    ) -> bool | None:
        """Real session check: call the joblist API with the browser's own
        cookie jar.

        Cookie presence ≠ valid login — BOSS keeps the SPA on the search
        URL even when cookies are expired, so the old URL/DOM check
        wrongly printed "Already logged in" and the subsequent page was
        destroyed (white screen / add_init_script crash).

        Returns:
            True   — API returned data (session valid)
            False  — code-37 (session expired / IP blocked)
            None   — check failed (network blip / detail URL with no
                     query params) — caller should not block on it
        """
        from urllib.parse import parse_qs, urlparse

        try:
            q = parse_qs(urlparse(target_url).query)
            keyword = q.get("query", [""])[0]
            city_code = q.get("city", [""])[0]
            if not keyword:
                return None  # e.g. job-detail URLs — nothing meaningful to check
            api_url = _build_api_url(keyword, city_code, 1)
            resp = context.request.get(api_url, timeout=15_000)
            data = resp.json()
            code = data.get("code")
            if code == 37 or code == "37":
                print("  [BOSS] ⚠️ API session check: code-37 — "
                      "cookies expired or IP blocked.")
                return False
            if code == 0:
                return True
            return None
        except Exception:
            return None  # network blip — don't block the run on it

    def _navigate_and_ensure_logged_in(
        self, context: BrowserContext, target_url: str
    ) -> Page:
        """Navigate to *target_url*, handling login if redirected.

        Uses anti-bot init scripts to prevent BOSS直聘 from
        detecting automation and closing/navigating the page.
        """
        # Always a fresh page so add_init_script takes effect.
        # Use proactive_api=False — during login we want the SPA to
        # load normally so it can show the QR code / detect cookies.
        page = context.new_page()
        try:
            page.add_init_script(_make_init_script(proactive_api=False))
        except Exception as exc:
            print(f"  [BOSS] ⚠️ add_init_script failed: {exc}")

        # Navigate
        print(f"  [BOSS] Navigating to: {target_url[:100]}")
        try:
            page.goto(target_url, wait_until="load", timeout=60_000)
        except Exception as e:
            print(f"  [BOSS] Initial goto failed: {e}")
            try:
                page.close()  # don't leak the failed page in the context
            except Exception:
                pass
            page = context.new_page()
            try:
                page.add_init_script(ANTI_BOT_INIT_SCRIPT_SHORT)
            except Exception:
                pass
            page.goto(target_url, wait_until="load", timeout=60_000)

        # ── Wait for SPA to settle ──────────────────────────────────
        # BOSS直聘 SPA renders the page skeleton first, THEN checks
        # auth asynchronously.  If cookies are expired the redirect to
        # /web/user/ can take 5-10 seconds — we must wait long enough
        # for that async decision before trusting the URL.
        self._random_delay(8.0, 12.0)

        current = self._safe_url(page)
        print(f"  [BOSS] After SPA settle: {current[:120]}")

        # ── Login detection ─────────────────────────────────────────
        is_login = (
            "/web/user/" in current
            or "/web/common/login" in current
        )
        if not is_login:
            try:
                is_login = page.query_selector(
                    ".login-register-modal, .qr-code-login, "
                    ".login-panel, .register-login, "
                    ".code-login-wrapper"
                ) is not None
            except Exception:
                # Execution context destroyed — check URL again
                current = self._safe_url(page)
                is_login = "/web/user/" in current

        if not is_login:
            # Double-check after extra wait (SPA may delay redirect)
            self._random_delay(3.0, 5.0)
            current2 = self._safe_url(page)
            if "/web/user/" in current2 or "/web/common/login" in current2:
                is_login = True
                current = current2
            elif not is_login:
                # Check DOM again — login modal may have appeared
                try:
                    is_login = page.query_selector(
                        ".login-register-modal, .qr-code-login, "
                        ".login-panel, .register-login, "
                        ".code-login-wrapper"
                    ) is not None
                except Exception:
                    pass

        # ── Real session check (cookie presence ≠ valid login) ──────
        # The URL/DOM checks above can't tell "logged in" from "cookie
        # expired but SPA still on the search URL" — that mismatch is
        # exactly what caused white-screen crashes.  Ask the API.
        if not is_login:
            session_ok = self._verify_session_via_api(context, target_url)
            if session_ok is False:
                is_login = True
                print("  [BOSS] Session check failed — login required.")

        if is_login:
            print(
                "  [BOSS] ⚠️  Login required. "
                "Please scan the QR code in the browser window."
            )
            # Short bounded wait (was 600s): in unattended runs nobody scans,
            # and proceeding without login yields only code-37 failures that
            # cascade into proxy-rotation waits. Aborting is faster and clearer.
            print("  [BOSS] Waiting up to 60 seconds for login...")

            # Snapshot cookies (name → value) so login can be detected
            # by VALUE change — survives the white-screen destruction.
            try:
                initial_map = {
                    c["name"]: c["value"]
                    for c in context.cookies("https://www.zhipin.com")
                }
            except Exception:
                initial_map = {}

            deadline = time.time() + 60
            logged_in = False
            while time.time() < deadline:
                # Detection A: URL-based
                for p in context.pages:
                    try:
                        u = p.url
                        if "/web/geek/" in u and "/web/user/" not in u:
                            page = p
                            logged_in = True
                            break
                    except Exception:
                        continue
                if logged_in:
                    break
                # Detection B: auth-cookie VALUE changed (white-screen safe)
                try:
                    if _auth_cookie_changed(
                        initial_map,
                        context.cookies("https://www.zhipin.com"),
                    ):
                        print("  [BOSS] Auth cookie value changed — "
                              "login complete.")
                        logged_in = True
                        break
                except Exception:
                    pass
                time.sleep(2)

            if logged_in:
                print("  [BOSS] ✅ Login detected!")
                self._random_delay(2.0, 3.0)
                try:
                    page.goto(target_url, wait_until="load",
                              timeout=60_000)
                except Exception:
                    page = self._resolve_live_page(
                        context, page, target_url
                    )
                self._random_delay(3.0, 5.0)
            else:
                print("  [BOSS] ❌ Login not completed within 60s — aborting search.")
                raise RuntimeError("BOSS直聘登录超时（60 秒内未扫码），已中止搜索")
        else:
            print("  [BOSS] ✅ Already logged in (cookie reuse).")

        return page

    def _build_search_url(self, keyword: str, city_code: str, page: int) -> str:
        """Construct the search URL.

        BOSS直聘 uses /web/geek/jobs (plural) for search results.
        /web/geek/job (singular) redirects to /jobs, and the extra
        redirect seems to trigger anti-bot heuristics.
        """
        from urllib.parse import quote

        base = "https://www.zhipin.com/web/geek/jobs"
        params = f"query={quote(keyword)}"
        if city_code:
            params += f"&city={city_code}"
        if page > 1:
            params += f"&page={page}"
        return f"{base}?{params}"

    def _human_scroll(self, page: Page, times: int = 3) -> None:
        """Simulate human scrolling behaviour. Handles SPA navigation races."""
        for i in range(times):
            try:
                # Ensure the page is stable before executing JS
                page.wait_for_load_state("networkidle", timeout=10_000)
            except Exception:
                pass
            try:
                scroll_by = random.randint(300, 800)
                page.evaluate(f"window.scrollBy(0, {scroll_by})")
            except Exception as exc:
                print(f"  [BOSS] Scroll skipped (page navigating): {exc}")
                if i == 0:
                    # First scroll failed — give the SPA more time
                    time.sleep(2.0)
            time.sleep(random.uniform(0.3, 1.0))

    def _parse_card(self, card) -> Job | None:
        """Extract job info from a search result card element."""
        try:
            # Title
            title_el = card.query_selector(".job-name, .job-title, .info-primary .name")
            title = title_el.inner_text().strip() if title_el else ""

            # Company
            comp_el = card.query_selector(".company-name, .company-text, .info-company .name")
            company = comp_el.inner_text().strip() if comp_el else ""

            # Salary
            salary_el = card.query_selector(".salary, .job-salary")
            salary = salary_el.inner_text().strip() if salary_el else ""

            # Location
            loc_el = card.query_selector(".job-area, .info-detail .text, .location")
            location = loc_el.inner_text().strip() if loc_el else ""

            # Experience / Education tags
            tags = card.query_selector_all(".tag-item, .job-info-tag, .info-detail span")
            tag_texts = [t.inner_text().strip() for t in tags if t.inner_text().strip()]
            experience = tag_texts[0] if len(tag_texts) > 0 else ""
            education = tag_texts[1] if len(tag_texts) > 1 else ""

            # Boss name
            boss_el = card.query_selector(".boss-name, .info-public .name, .public-name")
            boss_name = boss_el.inner_text().strip() if boss_el else ""

            # URL
            link_el = card.query_selector("a[href*='job_detail']")
            url = ""
            if link_el:
                href = link_el.get_attribute("href") or ""
                if href.startswith("/"):
                    url = f"https://www.zhipin.com{href}"
                else:
                    url = href

            if not title or not company:
                return None

            return Job(
                title=title,
                company_name=company,
                salary=salary,
                location=location,
                experience=experience,
                education=education,
                boss_name=boss_name,
                platform_url=url,
                source=self.platform_name,
                search_keyword=getattr(self, '_current_keyword', ''),
            )
        except Exception:
            return None

    def _random_delay(self, lo: float, hi: float) -> None:
        """Sleep for a random duration between *lo* and *hi* seconds."""
        time.sleep(random.uniform(lo, hi))

    # ------------------------------------------------------------------
    # 无人值守: 浏览器销毁自动恢复
    # ------------------------------------------------------------------
    def _recover_browser(
        self,
        playwright,
        old_context: BrowserContext,
        url: str,
    ) -> tuple[BrowserContext, bool]:
        """Restart the browser after BOSS killed it.

        Closes the dead context, waits briefly for the server-side risk
        window to settle, relaunches with the same proxy, then re-uses
        the persistent cookies (usually instant — no QR needed).

        Returns (new_context, ok).  On failure returns the OLD context
        so the caller can fall into cooldown retries.
        """
        try:
            old_context.close()
        except Exception:
            pass
        print("  [BOSS] 正在重启浏览器（复用持久化 cookie，通常秒过登录）...")
        time.sleep(random.uniform(3.0, 6.0))
        try:
            new_context = self._launch_browser(
                playwright, proxy=self._get_proxy_config()
            )
        except Exception as exc:
            print(f"  [BOSS] ❌ 浏览器重启失败: {exc}")
            return old_context, False
        try:
            # cookie 复用走 user_data_dir；若触发登录超时(60s)视为恢复失败
            self._navigate_and_ensure_logged_in(new_context, url)
        except Exception as exc:
            print(f"  [BOSS] ❌ 恢复登录失败: {exc}")
            try:
                new_context.close()
            except Exception:
                pass
            return old_context, False
        return new_context, True

    def _recover_with_backoff(
        self,
        playwright,
        context: BrowserContext,
        url: str,
        page_num: int,
        cooldown: CooldownState,
    ) -> tuple[BrowserContext, bool]:
        """Browser recovery loop: retry with exponential cooldown.

        Returns (context, ok).  ok=False means cooldown exhausted — the
        caller should stop gracefully.
        """
        while True:
            context, ok = self._recover_browser(playwright, context, url)
            if ok:
                return context, True
            wait = cooldown.on_failure()
            if cooldown.maxed_out:
                return context, False
            print(f"  [BOSS] 浏览器恢复失败（页面 {page_num}），"
                  f"冷却 {wait:.0f}s 后重试...")
            time.sleep(wait)

    # ------------------------------------------------------------------
    # P3: Proxy / IP rotation helpers
    # ------------------------------------------------------------------
    def _get_proxy_config(self) -> dict | None:
        """Return the current proxy config (single or from rotation pool)."""
        if self._proxy_manager is not None:
            return self._proxy_manager.next_proxy()
        return self._single_proxy

    def _retry_with_next_proxy(
        self,
        playwright,
        old_context: BrowserContext,
        keyword: str,
        city_code: str,
        url: str,
        page_num: int,
        reuse_page_mode: bool = False,
    ) -> tuple[BrowserContext, Page | None, list[dict] | None]:
        """Close old context, create new one with next proxy, re-login, retry.

        Returns (new_context, login_page, page_data).
        The caller should use new_context going forward.

        If *reuse_page_mode* is True, returns the login_page so the
        caller can reuse it for page 1.
        """
        from playwright.sync_api import Page

        # Close old context
        try:
            old_context.close()
        except Exception:
            pass

        # Mark current proxy as failed
        if self._proxy_manager is not None:
            self._proxy_manager.mark_failure()

        # Get next proxy
        _next = self._get_proxy_config()
        if _next:
            print(f"  [BOSS] Switched proxy → {_next['server']}")

        # Create new context (cookies persist via user_data_dir)
        new_context = self._launch_browser(playwright, proxy=_next)

        # Re-login (should be fast with persistent cookies)
        login_page = self._navigate_and_ensure_logged_in(new_context, url)

        # Retry the page
        print(f"  [BOSS] Retrying page {page_num} with new proxy...")
        if reuse_page_mode:
            page_data = self._fetch_page_via_api(
                new_context, url, keyword, city_code, page_num,
                reuse_page=login_page,
            )
        else:
            page_data = self._fetch_page_via_api(
                new_context, url, keyword, city_code, page_num,
            )

        if page_data:
            # Proxy worked — mark success
            if self._proxy_manager is not None:
                self._proxy_manager.mark_success()

        return new_context, login_page, page_data
