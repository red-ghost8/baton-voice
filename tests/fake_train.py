"""A pretend training script. 1,800 steps of 0.1 seconds are 3 minutes. It counts, and its "reward" grows with the steps.

    fake_train.py --steps 1800 --pause 0.1 --seed 7 [--mode crash | nan | stuck | nothing]
"""
import argparse
import random
import time

import jarvis_run as run

parser = argparse.ArgumentParser()
parser.add_argument("--steps", type=int, default=1800)
parser.add_argument("--pause", type=float, default=0.1)
parser.add_argument("--seed", type=int, default=7)
parser.add_argument("--mode", default="")
args = parser.parse_args()

run.total = args.steps
saved = run.load()
first, total, dice = saved or (1, 0.0, random.Random(args.seed))
print(f"starting at step {first}", flush=True)
for step in range(first, args.steps + 1):
    time.sleep(args.pause)
    total += dice.random()
    if args.mode == "crash" and step == 15:
        raise RuntimeError("pretend crash")
    if args.mode == "stuck" and step == 15:
        time.sleep(1000)
    reward = float("nan") if args.mode == "nan" and step == 12 else step / args.steps
    run.tick(step, lambda: (step + 1, total, dice), eval_reward=reward)
if args.mode != "nothing":
    with open("result.txt", "a") as file:
        file.write(f"{total!r}\n")
print("done", total)
