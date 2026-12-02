"""FastAPI app factory for the dashboard_tst collaboration platform.

Run from the dashboard_tst/ directory:

    uvicorn app.main:app --reload

See DESIGN.md. This process is the COLLABORATION + CONTROL plane only --
it never holds broker credentials and never submits orders. The
execution plane lives trusted-side.
"""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

_START_MONOTONIC = time.monotonic()

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import __version__ as APP_VERSION
from . import menus
from ._build import BUILD
from .services.glossary import describe as _gloss
from .config import settings
from .db import SessionLocal, init_db
from .models import APPROVED, User
from .routes import admin as admin_routes
from .routes import agent as agent_routes
from .routes import api as api_routes
from .routes import auth as auth_routes
from .routes import calendar as calendar_routes
from .routes import company_analysis as company_analysis_routes
from .routes import discussions as discussions_routes
from .routes import option_studies as option_studies_routes   # v4.279
from .routes import drawings as drawings_routes
from .routes import options as options_routes
from .routes import options_page as options_page_routes
from .routes import calc as calc_routes
from .routes import macro as macro_routes
from .routes import feedback as feedback_routes
from .routes import me as me_routes   # v4.304: /me - My profile (calendar alert links)
from .routes import logos as logos_routes
from .routes import finviz as finviz_routes
from .routes import matp as matp_routes
from .routes import patterns as patterns_routes
from .routes import pipeline as pipeline_routes
from .routes import curated as curated_routes
from .routes import portfolio as portfolio_routes
from .routes import spreads as spreads_routes
from .routes import ivscan as ivscan_routes
from .routes import research as research_routes
from .routes import sector as sector_routes
from .routes import strategy as strategy_routes
from .routes import insights as insights_routes
from .routes import studies as studies_routes
from .security import current_user, hash_password, require_admin

log = logging.getLogger("dashboard_tst")

APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))

def _ticker_logo(symbol, px: int = 16, cls: str = ""):
    """v4.221 (user: "I will want the logo of the ticker in wherever it is shown"): ``{{ ticker_logo(sym) }}`` - the
    logo badge (``GET /logo/<SYM>``, letters when there is none), ``px`` square, styled by ``.tk-logo`` in base.html."""
    from markupsafe import Markup, escape  # noqa: PLC0415

    from .services.logos import clean_symbol  # noqa: PLC0415

    s = clean_symbol(symbol)
    if not s:
        return Markup("")
    n = max(10, min(int(px or 16), 64))
    return Markup('<img class="tk-logo %s" src="/logo/%s" width="%d" height="%d" alt="" loading="lazy" decoding="async">'
                  % (escape(cls), escape(s), n, n))


# Expose the build version as a Jinja global on every templates env, so the
# sidebar logo (base.html) shows "v<version>" without each route passing it.
for _routes_mod in (
    auth_routes, matp_routes, studies_routes,
    finviz_routes, feedback_routes, admin_routes, agent_routes, pipeline_routes,
    research_routes, patterns_routes, strategy_routes, curated_routes,
    portfolio_routes, spreads_routes, ivscan_routes, options_page_routes,   # calc_routes: no page since v4.218
    company_analysis_routes, sector_routes, macro_routes, calendar_routes, insights_routes,
    discussions_routes,                                                      # v4.275
    option_studies_routes,                                                   # v4.279
    me_routes,                                                               # v4.304
):
    _routes_mod.templates.env.globals["version"] = APP_VERSION
    _routes_mod.templates.env.globals["nav_for"] = menus.nav_for   # access-filtered nav
    _routes_mod.templates.env.globals["gloss"] = _gloss            # metric-label tooltips
    _routes_mod.templates.env.globals["ticker_logo"] = _ticker_logo  # v4.221: the company logo beside a ticker
templates.env.globals["version"] = APP_VERSION
templates.env.globals["ticker_logo"] = _ticker_logo
templates.env.globals["nav_for"] = menus.nav_for
templates.env.globals["gloss"] = _gloss


def _bootstrap_admin_password() -> None:
    """password mode: seed an approved admin from env on first startup."""
    if not (settings.admin_email and settings.admin_password):
        return
    import datetime as _dt

    email = settings.admin_email.strip().lower()
    db = SessionLocal()
    try:
        if db.query(User).filter(User.email == email).first() is None:
            db.add(
                User(
                    email=email,
                    display_name="Admin",
                    password_hash=hash_password(settings.admin_password),
                    role="admin",
                    status=APPROVED,
                    approved_at=_dt.datetime.now(_dt.timezone.utc),
                )
            )
            db.commit()
            log.info("Seeded admin account %s", email)
    finally:
        db.close()


def _db_ok() -> bool:
    """Trivial connectivity probe for /status."""
    from sqlalchemy import text

    try:
        db = SessionLocal()
        try:
            db.execute(text("SELECT 1"))
            return True
        finally:
            db.close()
    except Exception:
        return False


def _attach_file_log() -> None:
    """Mirror the process log (uvicorn's included) into ``dashboard_tst/dashboard.log``.

    On Hermes the app runs under a Scheduled Task with no console and no
    redirect, so an unhandled exception in a request wrote its traceback to a
    stderr nobody could read (v4.62 post-deploy: the Portfolio board sat on
    "Checking your positions" and the only evidence was gone). A rotating file
    next to the app fixes that permanently; the path is already gitignored.
    Attached once, to the root logger and to uvicorn's, which does not propagate.
    """
    from logging.handlers import RotatingFileHandler

    path = APP_DIR.parent / "dashboard.log"
    root = logging.getLogger()
    if any(getattr(h, "baseFilename", None) == str(path) for h in root.handlers):
        return
    try:
        fh = RotatingFileHandler(path, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    except OSError as exc:  # read-only dir etc. — never block startup over a log
        log.warning("file log unavailable at %s: %s", path, exc)
        return
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    fh.setLevel(logging.INFO)
    root.addHandler(fh)
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)
    logging.getLogger("uvicorn").addHandler(fh)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _attach_file_log()
    init_db()
    # The Options Screener's own database (OPTIONS_SCREENER_DESIGN.md §2): migrated here
    # and by the Hermes screener collector. Soft-fail: a screener DB problem shows on the
    # Options page, it never stops the platform from booting.
    try:
        from .screener_db import init_screener_db
        init_screener_db()
    except Exception as exc:  # noqa: BLE001
        log.warning("screener database not ready: %s", exc)
    try:
        # load the market arrays in the background (~8 s for 1M contracts), so the first
        # screen does not wait for them; needs numpy (app/requirements.txt)
        from .services.screener import frame as _screener_frame
        _screener_frame.warm()
    except Exception as exc:  # noqa: BLE001
        log.warning("options screener engine not available: %s", exc)
    if settings.is_google_auth:
        # google mode: admin is auto-promoted on first sign-in (routes/auth.py).
        if not settings.google_configured:
            log.warning(
                "auth_mode=google but Google OAuth is not configured "
                "(TST_GOOGLE_CLIENT_ID / TST_GOOGLE_CLIENT_SECRET). Sign-in unavailable."
            )
    else:
        _bootstrap_admin_password()
    if settings.secret_is_default:
        log.warning(
            "TST_SECRET_KEY is the insecure default. Set a real secret before exposing this app."
        )
    # Pre-warm the Sector & Industry data in the background so it loads instantly:
    # ETF aligned closes (Yahoo, cheap) + all 11 sector industry maps (disk-cached,
    # so this only re-scrapes when the 6h cache is stale). Runs at startup AND every
    # ~5h thereafter, so the 6h Finviz cache never expires under a long-running
    # server (was startup-only -> the first click after 6h paid a cold ~6s scrape).
    # Daemon; soft-fail.
    import threading
    import time as _time

    _REWARM_EVERY_S = 5 * 3600  # < the 6h finviz disk-cache TTL, so it never goes cold

    def _prewarm_sectors():
        while True:
            try:
                from .services.etf import ETF_UNIVERSE, rrg_series, sector_returns
                sector_returns()
                rrg_series()
                from .services.industry import sector_industries
                for _sym, _ in ETF_UNIVERSE:
                    try:
                        sector_industries(_sym)
                    except Exception:  # noqa: BLE001
                        pass
            except Exception:  # noqa: BLE001
                pass
            _time.sleep(_REWARM_EVERY_S)

    threading.Thread(target=_prewarm_sectors, daemon=True, name="prewarm-sectors").start()
    # v4.222: the ticker logos are downloaded in the background (watchlists first), so a page never waits for one
    try:
        from .services import logos as _logos
        _logos.start_background()
    except Exception as exc:  # noqa: BLE001
        log.warning("ticker logo download not started: %s", exc)
    # v4.243: the Macro topics' series (FRED / Yahoo) are refreshed once a day in the background
    try:
        from .services import macro_refresh as _macro_refresh
        _macro_refresh.start_background()
    except Exception as exc:  # noqa: BLE001
        log.warning("macro series refresh not started: %s", exc)
    # v4.250: the Sector Chart's ticker -> sector / industry map (the 11 Finviz sector screens;
    # minutes cold when Finviz throttles) is built in the background a minute after start, so
    # the first visitor's Holdings table has its columns. TST_SECTOR_PREWARM=0 switches it off.
    try:
        from .services import sector_chart as _sector_chart
        _sector_chart.start_prewarm()
    except Exception as exc:  # noqa: BLE001
        log.warning("sector industry map prewarm not started: %s", exc)
    # v4.275: the discussions sync - Telegram long-poll + Discord thread re-reads (DISCUSSIONS_DESIGN.md §4)
    try:
        from .services import discussion_sync as _discussion_sync
        _discussion_sync.start_background()
    except Exception as exc:  # noqa: BLE001
        log.warning("discussions sync not started: %s", exc)
    # v4.304: the calendar alerts - one daily digest of releases + earnings (CALENDAR_ALERTS_DESIGN.md §4)
    try:
        from .services import cal_alerts as _cal_alerts
        _cal_alerts.start_background()
    except Exception as exc:  # noqa: BLE001
        log.warning("calendar alerts not started: %s", exc)
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="dashboard_tst - trend & swing collaboration",
        debug=settings.debug,
        lifespan=lifespan,
    )
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie=settings.session_cookie,
        https_only=settings.session_https_only,
        same_site="lax",
    )
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    app.include_router(auth_routes.router)
    # page routers carry a per-menu access guard (blocks direct URLs; nav hides them too)
    app.include_router(matp_routes.router, dependencies=[Depends(menus.require_menu("matp"))])
    app.include_router(studies_routes.router, dependencies=[Depends(menus.require_menu("studies"))])
    app.include_router(company_analysis_routes.router, dependencies=[Depends(menus.require_menu("company_analysis"))])
    app.include_router(sector_routes.router, dependencies=[Depends(menus.require_menu("sector"))])
    app.include_router(macro_routes.router, dependencies=[Depends(menus.require_menu("macro"))])
    # Calendar — the combined month view (economic releases + earnings on one grid).
    app.include_router(
        calendar_routes.router,
        dependencies=[Depends(menus.require_menu("calendar_month"))],
    )
    # Data Ingest (Finviz filter manager) is ADMIN-ONLY now — lives under Settings.
    app.include_router(finviz_routes.router, dependencies=[Depends(require_admin)])
    # Chart drawings — used from several pages (Watchlist, Company, Studies,
    # Sector), so no per-menu gate; require_user + user_id scoping live in the router.
    app.include_router(drawings_routes.router)
    # The Options page (basket · card · My rules, 2026-10-04): fixed paths under
    # /options must precede the legacy /options/{symbol} catch-all below, so this
    # router is included FIRST; it carries the per-menu gate the legacy one does not.
    app.include_router(options_page_routes.router,
                       dependencies=[Depends(menus.require_menu("options"))])
    # The option calculator (OPTION_CALCULATOR_DESIGN.md steps 2-3): the member's setups,
    # the lane's results, "compute now", their defaults.
    app.include_router(calc_routes.router,
                       dependencies=[Depends(menus.require_menu("calc"))])
    # Options chain (TWS-sourced) — used from the Watchlist pane; require_user
    # only, no per-menu gate, same as the drawings API.
    app.include_router(options_routes.router)
    app.include_router(feedback_routes.router)
    app.include_router(me_routes.router)              # v4.304: /me - My profile (CALENDAR_ALERTS_DESIGN.md §5)
    app.include_router(logos_routes.router)          # v4.221: GET /logo/<SYM>
    app.include_router(discussions_routes.router)    # v4.275: /discussions (DISCUSSIONS_DESIGN.md)
    app.include_router(option_studies_routes.router) # v4.279: /setups/option/<id> - a shared option setup
    app.include_router(admin_routes.router)
    app.include_router(agent_routes.router)
    app.include_router(api_routes.router)
    app.include_router(pipeline_routes.router)
    app.include_router(research_routes.router, dependencies=[Depends(menus.require_menu("macro", "company"))])
    app.include_router(strategy_routes.router, dependencies=[Depends(menus.require_menu("strategy"))])
    app.include_router(insights_routes.router, dependencies=[Depends(menus.require_menu("industry"))])   # v4.242
    # Curated — per-member dated calls with entry/stop/target, judged from prices.
    app.include_router(curated_routes.router, dependencies=[Depends(menus.require_menu("curated"))])
    app.include_router(portfolio_routes.router,
                       dependencies=[Depends(menus.require_menu("positions", "options"))])
    # Options > Spread — the bull put spread screener (2026-09-13).
    # Options > IV Rank - the member's TWS High IV Rank scan as a watchlist (2026-09-18).
    app.include_router(ivscan_routes.router,
                       dependencies=[Depends(menus.require_menu("ivscan", "options"))])
    app.include_router(spreads_routes.router,
                       dependencies=[Depends(menus.require_menu("spreads", "options"))])
    # Pattern Trainer — re-enabled 2026-06-17 (user is re-learning the ascending-
    # triangle detector). Menu-gated like the other pages; the ('patterns',...)
    # entry in menus.py restores the nav + access. (Was briefly aborted earlier the
    # same day; detector/calibrate engine verified working before re-enabling.)
    app.include_router(patterns_routes.router,
                       dependencies=[Depends(menus.require_menu("patterns"))])

    @app.get("/health")
    def health():
        return {"status": "ok", "version": APP_VERSION}

    @app.get("/status")
    def status_endpoint():
        """Lightweight, unauthenticated operational status for monitoring
        (status_check.ps1). Non-sensitive only -- no user data, no counts."""
        return {
            "status": "ok",
            "version": APP_VERSION,
            "build": BUILD,
            "auth_mode": settings.auth_mode,
            "db_ok": _db_ok(),
            "uptime_seconds": round(time.monotonic() - _START_MONOTONIC, 1),
        }

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, user: User | None = Depends(current_user)):
        # Go straight to the login page for visitors (no marketing landing).
        if user is None:
            return RedirectResponse(url="/login", status_code=303)
        # Approved members land on their landing page (the Calendar by default);
        # pending/disabled users see the awaiting-approval page.
        if user.is_approved:
            return RedirectResponse(url=menus.landing_for(user), status_code=303)
        return templates.TemplateResponse(request, "dashboard.html", {"user": user})

    return app


app = create_app()
