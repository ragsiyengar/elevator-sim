import csv
import json

from elevator_sim.cli import main


def test_cli_writes_all_outputs(tmp_path):
    reqs = tmp_path / "r.csv"
    reqs.write_text("time,id,source,dest\n0,passenger1,1,51\n0,passenger2,1,37\n10,passenger3,20,1\n")
    out = tmp_path / "out"
    assert main(["run", str(reqs), "-e", "2", "-o", str(out), "-q"]) == 0
    for name in ("positions.csv", "passengers.csv", "events.csv", "summary.json", "summary.txt"):
        assert (out / name).exists()
    rows = list(csv.reader(open(out / "positions.csv")))
    assert rows[0] == ["time", "E0", "E1"]
    assert [int(r[0]) for r in rows[1:]] == list(range(len(rows) - 1))
    summary = json.loads((out / "summary.json").read_text())
    assert summary["delivered"] == 3
    assert summary["wait_time"]["max"] == 43


def test_cli_reports_bad_input(tmp_path, capsys):
    reqs = tmp_path / "r.csv"
    reqs.write_text("time,id,source,dest\n0,a,3,3\n")
    assert main(["run", str(reqs), "-o", str(tmp_path / "o")]) == 1
    assert "source and dest" in capsys.readouterr().err


def test_cli_rejects_zero_floors(tmp_path, capsys):
    reqs = tmp_path / "r.csv"
    reqs.write_text("time,id,source,dest\n0,a,1,5\n")
    assert main(["run", str(reqs), "--floors", "0", "-o", str(tmp_path / "o")]) == 1
    assert "at least two floors" in capsys.readouterr().err


def test_cli_marginal_cost_and_alpha(tmp_path, capsys):
    reqs = tmp_path / "r.csv"
    reqs.write_text("time,id,source,dest\n0,passenger1,1,51\n0,passenger2,1,37\n10,passenger3,20,1\n")

    out = tmp_path / "out_a2"
    assert main(["run", str(reqs), "-e", "2", "-s", "marginal_cost", "--alpha", "2.0", "-o", str(out), "-q"]) == 0
    summary = json.loads((out / "summary.json").read_text())
    assert summary["scheduler"] == "marginal_cost_a2"
    assert summary["delivered"] == 3

    out_fair = tmp_path / "out_fair"
    assert main(["run", str(reqs), "-e", "2", "-s", "fair", "-o", str(out_fair), "-q"]) == 0
    fair_summary = json.loads((out_fair / "summary.json").read_text())
    assert fair_summary["scheduler"] == "marginal_cost_a2"

    # --alpha is rejected for non-marginal-cost schedulers.
    assert main(["run", str(reqs), "-s", "nearest", "--alpha", "2.0", "-o", str(tmp_path / "bad")]) == 1
    assert "--alpha" in capsys.readouterr().err


def test_cli_zoned_and_zones_flag(tmp_path, capsys):
    reqs = tmp_path / "r.csv"
    reqs.write_text("time,id,source,dest\n0,passenger1,1,51\n0,passenger2,1,37\n10,passenger3,20,1\n")

    out = tmp_path / "out_zoned"
    assert main(["run", str(reqs), "-e", "4", "-s", "zoned", "--zones", "2", "-o", str(out), "-q"]) == 0
    summary = json.loads((out / "summary.json").read_text())
    assert summary["scheduler"] == "zoned_z2"
    assert summary["delivered"] == 3

    # --zones is rejected for non-zoned schedulers.
    assert main(["run", str(reqs), "-s", "nearest", "--zones", "2", "-o", str(tmp_path / "bad")]) == 1
    assert "--zones" in capsys.readouterr().err


def test_cli_generate_express_scenario_and_plot(tmp_path):
    gen_csv = tmp_path / "up.csv"
    assert main(["generate", "--pattern", "up_peak", "-n", "40", "-f", "20", "--rate", "0.6", "--seed", "1", "-o", str(gen_csv)]) == 0
    assert gen_csv.exists()

    scen = tmp_path / "scen.json"
    scen.write_text('{"events": [{"type": "fire", "start": 20, "end": 45, "recall_floor": 1}]}')

    out = tmp_path / "run_out"
    rc = main([
        "run", str(gen_csv), "-e", "4", "-f", "20", "-c", "6",
        "-s", "marginal_cost", "--express", "E1:1-10", "--express", "E2,E3:1,11-20",
        "--scenario", str(scen), "--max-wait", "120", "--plot", "-o", str(out), "-q",
    ])
    assert rc == 0
    assert (out / "space_time.svg").exists()
    summary = json.loads((out / "summary.json").read_text())
    assert summary["delivered"] + summary["evacuated"] == 40


def test_cli_compare_smoke(tmp_path):
    out = tmp_path / "cmp"
    rc = main(["compare", "-o", str(out), "-n", "25", "-e", "4", "-f", "20", "-c", "6", "--seeds", "1", "-q"])
    assert rc == 0
    assert (out / "comparison.md").exists()
    assert (out / "figures" / "fairness_curve.svg").exists()
