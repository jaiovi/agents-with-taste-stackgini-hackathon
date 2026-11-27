import subprocess
import sys

def run(cmd: list[str]):
    print(f"\n>>> {' '.join(cmd)}")
    res = subprocess.run(cmd)
    if res.returncode != 0:
        sys.exit(res.returncode)

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 run_pipeline.py live_10.csv")
        sys.exit(1)
    csv_in = sys.argv[1]
    run([sys.executable, "collect.py", csv_in])
    run([sys.executable, "analyze.py", csv_in, "stackgini-verdicts.csv"])
    run([sys.executable, "validate.py", "stackgini-verdicts.csv"])