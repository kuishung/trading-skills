"""v4.317: the issuer holdings readers for the industry ETFs - each parser on a sample of the
issuer's own file layout (as fetched 2026-12-08), the reader registry and the holdings table."""
from __future__ import annotations

import json

from app.services import etf_holdings as eh
from app.services import sector_chart as sc

ISHARES = """iShares Semiconductor ETF
Fund Holdings as of,"Dec 07, 2026"
Inception Date,"Jul 10, 2001"
Shares Outstanding,"1,000"
Stock,"-"
Bond,"-"
Cash,"-"
Other,"-"

Ticker,Name,Sector,Asset Class,Market Value,Weight (%),Notional Value,Quantity,Price,Location,Exchange,Currency,FX Rate,Market Currency,Accrual Date
"AMD","ADVANCED MICRO DEVICES","Information Technology","Equity","1,000.00","9.32","1,000.00","10.00","100.00","United States","NASDAQ","USD","1.00","USD","-"
"HEI A","HEICO CORP CLASS A","Industrials","Equity","500.00","2.10","500.00","5.00","100.00","United States","NYSE","USD","1.00","USD","-"
"IBE","IBERDROLA","Utilities","Equity","400.00","7.64","400.00","4.00","100.00","Spain","Madrid","EUR","1.10","EUR","-"
"-","CVR LINE","Health Care","Equity","0.00","0.00","0.00","1.00","0.00","United States","-","USD","1.00","USD","-"
"XTSLA","BLK CSH FND TREASURY SL AGENCY","Cash and/or Derivatives","Money Market","100.00","0.50","100.00","1.00","100.00","United States","-","USD","1.00","USD","-"
"IXTU6","S&P500 EMINI FUT","Cash and/or Derivatives","Futures","0.00","0.00","900.00","1.00","100.00","United States","-","USD","1.00","USD","-"

"The content contained herein is owned or licensed by BlackRock and/or its third-party information providers,
and may not be reproduced."
"""

ISHARES_IAI = """iShares U.S. Broker-Dealers & Securities Exchanges ETF
Fund Holdings as of,"Dec 07, 2026"
Inception Date,"May 01, 2006"
Shares Outstanding,"1,000"
Stock,"-"
Bond,"-"
Cash,"-"
Other,"-"

Ticker,Name,Type,Sector,Asset Class,Market Value,Notional Value,Quantity,Price,Location,Exchange,Currency,FX Rate,Market Currency,Accrual Date,Notional Weight,Market Weight
"GS","GOLDMAN SACHS GROUP","Equity","Financials","Equity","1,000.00","1,000.00","10.00","100.00","United States","NYSE","USD","1.00","USD","-","16.51","16.51"
"""

GLOBALX = """Global X Robotics & Artificial Intelligence ETF
Fund Holdings Data as of 12/07/2026
% of Net Assets,Ticker,Name,SEDOL,Market Price ($),Shares Held,Market Value ($)
0.17,ZBRA,ZEBRA TECHNOLOGIES CORP,2989356,250.00,100,25000.00
10.43,ISRG,INTUITIVE SURGICAL INC,2871301,500.00,2000,1000000.00
9.00,6861 JP,KEYENCE CORP,6490995,400.00,2000,800000.00
0.30,,CASH,,,,30000.00
-0.05,,JAPANESE YEN,,,,-5000.00
"The information above is as of the date shown and may change. Not an offer."
"""

FIRSTTRUST = """<html><body><p>Holdings of the Fund as of 12/7/2026</p>
<table cellpadding="0" class="fundSilverGrid" id="grid"><tr><td class="fundSilverGridHeader sortableColumn">Security Name</td><td class="fundSilverGridHeader">Identifier</td><td>CUSIP</td><td>Classification</td><td>Shares</td><td>Market Value</td><td>Weighting</td></tr>
<tr><td>Palo Alto Networks, Inc.</td><td>PANW</td><td>697435105</td><td>Common Stock</td><td>1,000</td><td>$1,000.00</td><td>8.84%</td></tr>
<tr class='alternateFundSilverGridRow'><td>Thales S.A. &amp; Co</td><td>HO.FP</td><td></td><td>Common Stock</td><td>100</td><td>$100.00</td><td>1.20%</td></tr>
<tr><td>US Dollar</td><td>$USD</td><td></td><td>Other</td><td>-10</td><td>($10.00)</td><td>0.10%</td></tr>
</table></body></html>"""

VANGUARD = {"latestEffectiveDate": "2026-10-31",
            "2026-10-31": {"equity": [{"ticker": "PLD", "holdingName": "Prologis Inc", "percentOfFunds": 6.48646},
                                      {"ticker": "WELL", "holdingName": "Welltower Inc", "percentOfFunds": 8.9146},
                                      {"ticker": "", "holdingName": "NEW YORK REIT IN", "percentOfFunds": ""}],
                           "shortTermReserves": [{"ticker": "", "holdingName": "Cash", "percentOfFunds": 0.25}]}}

VANECK_ROWS = [
    {"A": "Daily Holdings (%)  12/07/2026"},
    {},
    {"A": "Number", "B": "Ticker", "C": "Holding Name", "D": "Identifier (FIGI)", "E": "Shares", "F": "Asset Class",
     "G": "Market Value (US$)", "H": "Notional Value", "I": "% of Net Assets"},
    {"A": "1", "B": "NVDA", "C": "Nvidia Corp", "D": "BBG", "E": "10", "F": "Stock", "G": "1000", "H": "", "I": "15.94%"},
    {"A": "2", "B": "BAYN GR", "C": "Bayer Ag", "D": "BBG", "E": "10", "F": "Stock", "G": "900", "H": "", "I": "9.02%"},
    {"A": "3", "B": "-USD CASH-", "C": "US Dollar", "D": "", "E": "", "F": "Cash Bal", "G": "10", "H": "", "I": "0.10%"},
    {"A": "4", "B": " -- ", "C": "Other/Cash", "D": "", "E": "", "F": "Cash", "G": "5", "H": "", "I": "0.05%"},
    {"A": "Holdings are subject to change."},
]


def test_ishares_csv_is_parsed_by_column_name_with_foreign_lines_flagged():
    t = eh._parse_ishares(ISHARES, "SOXX")
    assert t["as_of"] == "2026-12-07" and t["source"] == "iShares"
    assert [(r["symbol"], r["weight"], r.get("foreign", False)) for r in t["rows"]] == [
        ("AMD", 9.32, False), ("HEI.A", 2.1, False), ("IBE", 7.64, True)]      # cash, the future, the "-" line dropped
    assert eh._parse_ishares(ISHARES_IAI, "IAI")["rows"] == [{"symbol": "GS", "name": "GOLDMAN SACHS GROUP", "weight": 16.51}]
    assert eh._ISHARES_URL.format(pid=eh._ISHARES_ID["ITB"]) == "https://www.ishares.com/us/products/239512/fund/latest-holdings.csv"


def test_global_x_csv_is_sorted_with_cash_and_currency_lines_dropped():
    t = eh._parse_globalx(GLOBALX, "BOTZ")
    assert t["as_of"] == "2026-12-07" and t["source"] == "Global X"
    assert [(r["symbol"], r["weight"]) for r in t["rows"]] == [("ISRG", 10.43), ("6861 JP", 9.0), ("ZBRA", 0.17)]
    assert t["rows"][1]["foreign"] is True and "foreign" not in t["rows"][0]


def test_first_trust_html_table_is_parsed():
    t = eh._parse_firsttrust(FIRSTTRUST, "CIBR")
    assert t["as_of"] == "2026-12-07" and t["source"] == "First Trust"
    assert [(r["symbol"], r["name"], r["weight"]) for r in t["rows"]] == [
        ("PANW", "Palo Alto Networks, Inc.", 8.84), ("HO.FP", "Thales S.A. & Co", 1.2)]     # $USD dropped
    assert t["rows"][1]["foreign"] is True


def test_invesco_keeps_a_foreign_listing_unpriced():
    data = {"effectiveDate": "2026-12-07", "holdings": [
        {"ticker": "NXT", "securityTypeCode": "COM", "issuerName": "Nextracker Inc", "percentageOfTotalNetAssets": 10.85},
        {"ticker": "3800", "securityTypeCode": "COM", "issuerName": "GCL Technology Holdings Ltd", "percentageOfTotalNetAssets": 3.32},
        {"ticker": "BCPG-R", "securityTypeCode": "DR", "issuerName": "BCPG PCL", "percentageOfTotalNetAssets": 0.53},
        {"ticker": "NQU6", "securityTypeCode": "IFUT", "issuerName": "NASDAQ 100 FUT", "percentageOfTotalNetAssets": 1.0},
        {"ticker": "", "securityTypeCode": "CURR", "issuerName": "US Dollar", "percentageOfTotalNetAssets": 0.2}]}
    t = eh._parse_invesco(data, "TAN")
    assert [(r["symbol"], r["weight"], r.get("foreign", False)) for r in t["rows"]] == [
        ("NXT", 10.85, False), ("3800", 3.32, True), ("BCPG-R", 0.53, True)]
    assert "idType=cusip" in eh._INVESCO_URL.format(sym=eh._INVESCO_CUSIP["TAN"]).replace("idType=ticker", "idType=cusip")


def test_vanguard_month_end_json_and_vaneck_workbook_are_parsed():
    t = eh._parse_vanguard(json.loads(json.dumps(VANGUARD)), "VNQ")
    assert t["as_of"] == "2026-10-31" and t["source"] == "Vanguard (month-end)"
    assert [(r["symbol"], r["weight"]) for r in t["rows"]] == [("WELL", 8.9146), ("PLD", 6.48646)]
    v = eh._parse_vaneck(VANECK_ROWS, "SMH")
    assert v["as_of"] == "2026-12-07" and v["source"] == "VanEck"
    assert [(r["symbol"], r["weight"], r.get("foreign", False)) for r in v["rows"]] == [("NVDA", 15.94, False), ("BAYN GR", 9.02, True)]


def test_every_industry_etf_has_a_reader_except_the_blocked_one():
    assert eh.reader_for("XBI") is eh._ssga and eh.reader_for("TAN") is eh._invesco and eh.reader_for("SOXX") is eh._ishares
    assert eh.reader_for("GDX") is eh._vaneck and eh.reader_for("URA") is eh._globalx
    assert eh.reader_for("SKYY") is eh._firsttrust and eh.reader_for("VNQ") is eh._vanguard
    assert eh.reader_for("JETS") is None and eh.reader_for("QQQ") is eh._invesco and eh.reader_for("xlk") is eh._ssga
    missing = [s for s in sc.INDUSTRY_SYMBOLS if eh.reader_for(s) is None]
    assert missing == ["JETS"]
    assert "blocks automated reads" in eh.holdings("JETS")["error"]
    assert "No holdings source is wired" in eh.holdings("NOPE")["error"]


def test_the_holdings_table_names_an_industry_fund_and_skips_pricing_foreign_lines(monkeypatch):
    monkeypatch.setattr(eh, "holdings", lambda s: {"symbol": s, "as_of": "2026-12-07", "source": "iShares", "stale": False, "error": None,
                                                   "rows": [{"symbol": "DHI", "name": "D R HORTON", "weight": 18.02},
                                                            {"symbol": "6861 JP", "name": "KEYENCE CORP", "weight": 9.0, "foreign": True},
                                                            {"symbol": "PHM", "name": "PULTEGROUP", "weight": 11.42}]})
    monkeypatch.setattr(sc, "industry_map", lambda **kw: ({}, "ready"))
    asked = []

    def fake_fetch(symbols, rng):
        asked.extend(symbols)
        return {s: (["2026-12-04", "2026-12-05"], [100.0, 110.0]) for s in symbols}

    monkeypatch.setattr(sc, "_fetch_many", fake_fetch)
    t = sc.holdings_table("ITB", cap=1)
    assert t["name"] == "Home construction" and t["full_name"] == "iShares U.S. Home Construction ETF"
    assert asked == ["DHI"] and t["capped"] == 1 and t["n"] == 3
    rows = {r["symbol"]: r for r in t["rows"]}
    assert rows["DHI"]["last"] == 110.0 and rows["6861 JP"]["foreign"] is True and rows["6861 JP"]["last"] is None
    assert [r["symbol"] for r in t["rows"]] == ["DHI", "PHM", "6861 JP"]            # weight order, the foreign line among them
    assert sc.holdings_table("XLK", cap=1)["name"] == "Technology"
