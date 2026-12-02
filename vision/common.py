"""
비전 데이터 준비 공통 함수 (prepare_mvtec.py, prepare_neu.py)

- 분할은 시드 고정 층화 분할: 같은 입력이면 항상 같은 결과 (파일 목록을 정렬한 뒤 섞는다)
- 분할 결과는 vision/splits/*.csv 매니페스트로 커밋한다 (이미지 없이 상대 경로만 - 원본 데이터는 라이선스상 커밋 금지)
"""
import csv
import random
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Sequence

SEED = 42


def stratified_split(keys: Sequence[str], strata: Sequence[str], ratios: Dict[str, float],
                     seed: int = SEED) -> Dict[str, str]:
    """keys를 strata(층) 별로 ratios 비율에 맞춰 나눈다. 반환: {key: split 이름}

    각 층 안에서 정렬 → 시드 고정 셔플 → 앞에서부터 비율대로 자른다. 반올림 오차는 마지막 split이 가져간다.
    층 크기가 작아도 앞 split들이 0건이 되지 않도록, 층이 split 수 이상이면 각 split에 최소 1건을 준다.
    """
    if len(keys) != len(strata):
        raise ValueError("keys와 strata 길이가 다릅니다")
    if len(set(keys)) != len(keys):
        raise ValueError("keys에 중복이 있습니다")
    total = sum(ratios.values())
    if abs(total - 1.0) > 1e-9:
        raise ValueError(f"ratios 합이 1이 아닙니다: {total}")

    names = list(ratios)
    groups: Dict[str, List[str]] = defaultdict(list)
    for k, s in zip(keys, strata):
        groups[s].append(k)

    rng = random.Random(seed)
    result: Dict[str, str] = {}
    for stratum in sorted(groups):
        items = sorted(groups[stratum])
        rng.shuffle(items)
        n = len(items)
        counts = [int(round(n * ratios[name])) for name in names[:-1]]
        if n >= len(names):
            counts = [max(c, 1) for c in counts]
        # 앞 split들이 전체를 넘지 않게 (마지막 split 몫이 음수가 되면 뒤에서부터 줄임)
        while sum(counts) > n - (1 if n >= len(names) else 0):
            i = max(range(len(counts)), key=lambda j: counts[j])
            counts[i] -= 1
        start = 0
        for name, c in zip(names[:-1], counts):
            for k in items[start:start + c]:
                result[k] = name
            start += c
        for k in items[start:]:
            result[k] = names[-1]
    return result


def write_manifest(path: Path, rows: List[dict], fieldnames: List[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = sorted(rows, key=lambda r: (r["split"], r[fieldnames[0]]))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def summarize(rows: List[dict], by: str) -> str:
    """split × by 건수 표 (콘솔 출력용)"""
    table: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in rows:
        table[r[by]][r["split"]] += 1
    splits = sorted({r["split"] for r in rows})
    lines = [f"{by:<20}" + "".join(f"{s:>8}" for s in splits)]
    for key in sorted(table):
        lines.append(f"{key:<20}" + "".join(f"{table[key][s]:>8}" for s in splits))
    lines.append(f"{'(합계)':<20}" + "".join(f"{sum(table[k][s] for k in table):>8}" for s in splits))
    return "\n".join(lines)
