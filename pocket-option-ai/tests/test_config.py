

def test_watchlist_duplicates_removed():
    from app.config import TradingSettings
    t = TradingSettings(watchlist=["EURNZD_otc", "AUDCAD_otc", "EURNZD_otc", " CADJPY_otc"])
    assert t.watchlist == ["EURNZD_otc", "AUDCAD_otc", "CADJPY_otc"]
