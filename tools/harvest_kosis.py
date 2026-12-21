"""KOSIS OpenAPI 로 통계표를 받아 JSON 으로 저장한다(tools/build_priors_kosis.py 의 입력).

인증키는 https://kosis.kr/openapi 에서 각자 발급받아 환경변수 KOSIS_API 로 준다. 저장소에 키를 넣지 않는다.
사용:
  KOSIS_API=... python tools/harvest_kosis.py list B_7 tables_social.json     # 사회조사 목록(통계표 id)
  KOSIS_API=... python tools/harvest_kosis.py list B_8 tables_integ.json      # 사회통합실태조사
  KOSIS_API=... python tools/harvest_kosis.py get tables_social.json data/    # 표 내려받기(분당 200건 제한에 맞춰 늦춤)
특성 차원은 계·성별·연령대·학력만, 지역 차원은 전국만 받는다.
"""
import concurrent.futures as cf
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import threading
K = os.environ.get("KOSIS_API", "")  # 인증키는 환경변수로만 받는다(파일·저장소에 두지 않음)
_lock = threading.Lock(); _times = []
def _throttle(limit=170):
    while True:
        with _lock:
            now = time.time()
            while _times and now - _times[0] > 60: _times.pop(0)
            if len(_times) < limit:
                _times.append(now); return
        time.sleep(0.3)
def get(path, **p):
    _throttle()
    p["apiKey"] = K; p.setdefault("format", "json"); p.setdefault("jsonVD", "Y")
    u = "https://kosis.kr/openapi/" + path + "?" + urllib.parse.urlencode(p)
    for i in range(3):
        try:
            with urllib.request.urlopen(u, timeout=60) as r:
                t = r.read().decode("utf-8", "replace")
            try: j = json.loads(t)
            except Exception: return {"raw": t[:500]}
            if isinstance(j, dict) and str(j.get("err")) == "40":
                time.sleep(20); continue
            return j
        except Exception as e:
            err = e; time.sleep(2)
    return {"err": str(err)}


def list_tables(parent, out=None, seen=None):
    out = [] if out is None else out
    for x in get("statisticsList.do", method="getList", vwCd="MT_ZTITLE", parentListId=parent) or []:
        if not isinstance(x, dict):
            continue
        if x.get("TBL_ID"):
            out.append({"org": x["ORG_ID"], "tbl": x["TBL_ID"], "name": x.get("TBL_NM", "")})
        elif x.get("LIST_ID"):
            list_tables(x["LIST_ID"], out)
    return out


PRD = {"년": "Y", "2년": "F", "3년": "F", "4년": "F", "5년": "F", "부정기": "IR", "반기": "H", "분기": "Q", "월": "M"}
def one(t):
    fn = f"{out_dir}/{t['org']}_{t['tbl']}.json"
    if os.path.exists(fn): return "skip"
    meta = get("statisticsData.do", method="getMeta", type="ITM", orgId=t["org"], tblId=t["tbl"])
    prd = get("statisticsData.do", method="getMeta", type="PRD", orgId=t["org"], tblId=t["tbl"])
    if isinstance(meta, list) and not isinstance(prd, list):
        prd = [{"PRD_SE": "2년"}]
    if not isinstance(meta, list):
        json.dump({"t": t, "err": str(meta)[:200]}, open(fn, "w"), ensure_ascii=False); return "metaerr"
    objs = []
    for x in meta:
        if x["OBJ_ID"] != "ITEM" and x["OBJ_ID"] not in [o[0] for o in objs]:
            objs.append((x["OBJ_ID"], x["OBJ_NM"]))
    codes = {o: [(x["ITM_ID"], x["ITM_NM"]) for x in meta if x["OBJ_ID"] == o] for o, _ in objs}
    def wanted(n):
        s = re.sub(r"[\s\u00a0]+", "", str(n))
        if "*" in s: return False
        return (s in ("계", "전체", "남자", "여자", "남", "여", "초졸이하", "중졸", "고졸", "대졸이상", "중졸이하", "초등학교이하", "중학교", "고등학교", "대학이상")
                or re.fullmatch(r"\d+[∼~\-]\d+세", s) is not None or re.fullmatch(r"\d+세이상", s) is not None)
    params = {}
    for i, (o, nm) in enumerate(objs[:8]):
        cs = codes[o]
        nat = [c for c, n in cs if n in ("전국", "계") and ("행정" in nm or "시도" in nm or "지역" in nm)]
        if nat:
            params[f"objL{i+1}"] = nat[0]
        elif "특성" in nm:
            sel = [c for c, n in cs if wanted(n)]
            params[f"objL{i+1}"] = "+".join(sel) if 0 < len(sel) < len(cs) else "ALL"
        else:
            params[f"objL{i+1}"] = "ALL"
    se = PRD.get(prd[0].get("PRD_SE"), "Y")
    res = []
    for s2 in [se] + [x for x in ("F", "Y") if x != se]:
        for n in (20, 6, 2):
            d = get("Param/statisticsParameterData.do", method="getList", orgId=t["org"], tblId=t["tbl"], itmId="ALL", prdSe=s2, newEstPrdCnt=str(n), **params)
            if isinstance(d, list): res = d; break
        if res: break
    json.dump({"t": t, "objs": objs, "params": params, "se": se, "rows": [
        {k: r.get(k) for k in ("C1_NM", "C2_NM", "C3_NM", "C1_OBJ_NM", "C2_OBJ_NM", "C3_OBJ_NM", "ITM_NM", "PRD_DE", "DT", "UNIT_NM")} for r in res]},
        open(fn, "w"), ensure_ascii=False)
    return "ok" if res else "nodata"


def main():
    if not K:
        sys.exit("환경변수 KOSIS_API 에 인증키를 넣어 주세요.")
    if sys.argv[1] == "list":
        t = list_tables(sys.argv[2]); json.dump(t, open(sys.argv[3], "w"), ensure_ascii=False, indent=1)
        print(len(t), "tables")
        return
    global out_dir
    tables = json.load(open(sys.argv[2])); out_dir = sys.argv[3]; os.makedirs(out_dir, exist_ok=True)
    t0 = time.time()
    with cf.ThreadPoolExecutor(int(os.environ.get("NT", "6"))) as ex:
        st = list(ex.map(one, tables))
    import collections
    print(collections.Counter(st), round(time.time() - t0), "s")


if __name__ == "__main__":
    main()
