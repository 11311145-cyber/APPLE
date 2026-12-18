def to_min(t_str):
    """將 HH:MM 轉換為當日分鐘數"""
    h, m = map(int, t_str.split(":"))
    return h * 60 + m

def span(start, end, overnight=False):
    """計算時段起訖區間，跨夜自動加 1440 分鐘"""
    s, e = to_min(start), to_min(end)
    if overnight:
        e += 1440
    if e <= s:
        raise ValueError("起訖時間顛倒")
    return s, e

def overlap_minutes(a, b):
    """計算兩個時段區間的重疊分鐘數"""
    (s1, e1), (s2, e2) = a, b
    if s1 < e2 and s2 < e1:
        return min(e1, e2) - max(s1, s2)
    return 0

def is_valid(sug, fixed, buf=30):
    """規則護欄：檢查建議時段前後是否皆保留 buf 分鐘通勤緩衝"""
    s, e = sug
    return all(
        overlap_minutes((s, e), (fs - buf, fe + buf)) == 0
        for fs, fe in fixed
    )
