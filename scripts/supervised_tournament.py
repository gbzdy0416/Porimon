#!/usr/bin/env python3
"""锦标赛全自动监护人（supervised tournament runner）。

职责：
1. 启动前健康门：ping 连续 3 次成功才启动（与 start_when_healthy.sh 同逻辑）
2. 运行中实时监护：tail 实验日志，统计 "LLM output:"（成功）与失败行
   （"LLM parse/API" / "choose_move failed"）。滑动窗口内失败率超标 →
   判定 API 犯病 → 杀掉实验进程 → 回到健康门 → 恢复后 --resume 续跑
3. 实验正常退出（全部 matchup 完成）→ 监护人退出

用法：
    nohup python scripts/supervised_tournament.py \
        --run-dir /abs/path/to/run > /tmp/supervisor.log 2>&1 &

判断依据都写在 /tmp/supervisor.log 里，事后可查，但不需要盯。
"""
import argparse
import os
import re
import signal
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

PROJECT = Path("/Users/zhuodongyin/Desktop/thesisproject")
sys.path.insert(0, str(PROJECT / "scripts"))

# ---- 参数 ----
PING_INTERVAL_S = 60          # 健康门：每次 ping 间隔
PING_NEED_CONSECUTIVE = 3     # 健康门：需要连续成功次数
WINDOW_EVENTS = 200           # 滑动窗口大小（LLM 事件数）
FAIL_RATE_LIMIT = 0.15        # 窗口内失败率阈值
FAIL_COUNT_MIN = 10           # 窗口内至少这么多失败才触发（防小样本误杀）
CHECK_INTERVAL_S = 20         # 监护循环间隔
KILL_GRACE_S = 15             # SIGINT 后等待退出的时间

FAIL_PATTERNS = ("LLM parse/API", "choose_move failed")
SUCCESS_PATTERN = "LLM output:"


def log(msg: str) -> None:
    print(f"[supervisor {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def api_ping() -> bool:
    """用项目自己的调用路径测一次 API。"""
    try:
        from llm_api import chat_completion
        chat_completion(model=os.environ["OPENAI_MODEL"],
                        user_prompt="ping", system_prompt="test", max_tokens=8)
        return True
    except Exception as e:
        log(f"ping 失败: {type(e).__name__}: {str(e)[:100]}")
        return False


def health_gate() -> None:
    from run_agent_ablation_pool import _load_env_file, _default_env_file
    _load_env_file(_default_env_file())
    streak = 0
    while streak < PING_NEED_CONSECUTIVE:
        if api_ping():
            streak += 1
            log(f"健康门 ping 成功 {streak}/{PING_NEED_CONSECUTIVE}")
        else:
            streak = 0
        if streak < PING_NEED_CONSECUTIVE:
            time.sleep(PING_INTERVAL_S)
    log("健康门通过")


def run_tournament(run_dir: str) -> None:
    exp_log = PROJECT / "battle_log" / "multistage_tournament" / "supervised_experiment.log"
    window = deque(maxlen=WINDOW_EVENTS)  # 元素: True=成功, False=失败

    while True:
        health_gate()
        log("启动锦标赛 --resume ...")
        with open(exp_log, "ab", buffering=0) as lf:
            proc = subprocess.Popen(
                [sys.executable, "-u", "scripts/run_multistage_tournament.py",
                 "--resume", "--run-dir", run_dir],
                cwd=PROJECT, stdout=lf, stderr=subprocess.STDOUT,
                start_new_session=True,
            )

            position = os.path.getsize(exp_log) if os.path.exists(exp_log) else 0
            sick = False
            while proc.poll() is None:
                time.sleep(CHECK_INTERVAL_S)
                # 读新增日志
                try:
                    with open(exp_log, "rb") as f:
                        f.seek(position)
                        chunk = f.read().decode("utf-8", errors="ignore")
                        position = f.tell()
                except FileNotFoundError:
                    continue
                for line in chunk.splitlines():
                    if line.startswith(SUCCESS_PATTERN):
                        window.append(True)
                    elif any(p in line for p in FAIL_PATTERNS):
                        window.append(False)
                # 判定
                fails = window.count(False)
                total = len(window)
                if total >= 50 and fails >= FAIL_COUNT_MIN and fails / total > FAIL_RATE_LIMIT:
                    log(f"API 犯病判定：最近 {total} 个 LLM 事件中 {fails} 个失败"
                        f"（{fails/total:.0%} > {FAIL_RATE_LIMIT:.0%}）→ 杀掉实验")
                    sick = True
                    os.killpg(proc.pid, signal.SIGINT)
                    try:
                        proc.wait(timeout=KILL_GRACE_S)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
                    window.clear()
                    break

            if sick:
                log("实验已停，回到健康门等待 API 恢复")
                continue

            code = proc.returncode
            if code == 0:
                log("锦标赛正常退出（全部 matchup 完成）✅ 监护人下班")
                return
            log(f"锦标赛异常退出（code={code}），回到健康门后重试")
            # 异常退出也回到健康门，避免 API 故障期疯狂重启


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", required=True, help="锦标赛 run 目录（绝对路径）")
    args = ap.parse_args()
    if not os.path.isabs(args.run_dir):
        sys.exit("--run-dir 必须是绝对路径（脚本会 chdir）")
    log(f"监护人上线，run_dir={args.run_dir}")
    run_tournament(args.run_dir)


if __name__ == "__main__":
    main()
