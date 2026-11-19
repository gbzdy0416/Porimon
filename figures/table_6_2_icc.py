"""Table 6.2: 玩家宝可梦重要性评分的 ICC 一致性分析（净数据版）

输入：figures/data/pokemon_importance_ratings.csv
      （由 fig6_2_6_3_ratings.py 从锦标赛 run 目录的 attention_table 快照聚合生成；
       行=宝可梦物种，列=10 个 lt1 玩家，值=该玩家总结中该物种的平均重要性评分 1-10）

方法：pingouin.intraclass_corr，nan_policy="omit"（完整案例，n=456 个 10 评分者齐全的物种）。
输出六个 ICC 类型（与原文 Table 6.2 格式一致）：
  ICC(1,1) 单次评分·一致性；ICC(A,1) 单次·绝对一致；ICC(C,1) 单次·一致(随机评分者)
  ICC(1,k)/(A,k)/(C,k) 为对应的十人平均评分版本。
论文正文主看 ICC(A,1)；ICC(A,k) 说明聚合后的可靠性。

用法：python figures/table_6_2_icc.py
"""
import csv
from pathlib import Path

import pandas as pd
import pingouin as pg

CSV = Path(__file__).parent / "data" / "pokemon_importance_ratings.csv"


def main():
    rows = list(csv.reader(open(CSV)))
    header, data = rows[0], rows[1:]
    long = []
    for r in data:
        for j, name in enumerate(header[1:]):
            if r[j + 1]:
                long.append({"target": r[0], "rater": name, "score": float(r[j + 1])})
    df = pd.DataFrame(long)
    n_complete = (df.groupby("target")["score"].count() == len(header) - 1).sum()
    print(f"评分者: {len(header) - 1} 个玩家；完整案例物种数: {n_complete}")

    res = pg.intraclass_corr(df, targets="target", raters="rater",
                             ratings="score", nan_policy="omit")
    pd.set_option("display.width", 200)
    print(res.round(3).to_string(index=False))

    # LaTeX 输出（与论文 Table 6.2 同格式）
    print("\n--- LaTeX ---")
    print("\\begin{tabular}{lcrrrc}\n\\toprule")
    print("Type & ICC & $F$ & $\\text{df}_1$ & $\\text{df}_2$ & 95\\% CI \\\\")
    print("\\midrule")
    for _, r in res.iterrows():
        print(f"{r['Type']} & {r['ICC']:.3f} & {r['F']:.2f} & {int(r['df1'])} & "
              f"{int(r['df2'])} & [{r['CI95'][0]:.2f}, {r['CI95'][1]:.2f}] \\\\")
    print("\\bottomrule\n\\end{tabular}")


if __name__ == "__main__":
    main()
