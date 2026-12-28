import subprocess
import sys
from pathlib import Path


def test_ayuda_cli_muestra_subcomandos(tmp_path):
    script = Path(__file__).resolve().parents[1] / "thermo_cli.py"
    resultado = subprocess.run(
        [sys.executable, str(script), "--help"],
        cwd=tmp_path,
        env={},
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert resultado.returncode == 0, resultado.stderr
    assert "leer" in resultado.stdout.split()
    assert "correlacionar" in resultado.stdout.split()
