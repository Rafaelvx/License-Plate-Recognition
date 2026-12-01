# -*- coding: utf-8 -*-
"""
Diagnostico do Localizador de Placas
====================================
Rode este arquivo com o MESMO Python que voce usa para abrir o programa:

    python diagnostico_localizador.py

Ele mostra qual Python esta sendo usado, quais componentes estao instalados (e quais
estao quebrados), se a janela do tkinter abre e se o arquivo de configuracao esta
valido. O resultado tambem e salvo em diagnostico.txt (na pasta %APPDATA%\\LocalizadorPlacas).
"""
import importlib
import json
import os
import platform
import subprocess
import sys
import traceback

LINES = []


def out(text=""):
    print(text)
    LINES.append(text)


def check(modname, label, extra=None):
    """Importa o modulo; devolve (ok, versao/erro)."""
    try:
        mod = importlib.import_module(modname)
        ver = getattr(mod, "__version__", "") or getattr(mod, "version", "") or ""
        note = extra(mod) if extra else ""
        return True, f"{ver} {note}".strip()
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def cv2_note(mod):
    return "(com SIFT)" if hasattr(mod, "SIFT_create") else "(sem SIFT: atualize o opencv-python)"


def tk_window_test():
    try:
        import tkinter as tk

        root = tk.Tk()
        root.update()
        ver = tk.TkVersion
        root.destroy()
        return True, f"janela abriu (Tk {ver})"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def main():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    folder = os.path.join(base, "LocalizadorPlacas")

    out("=== DIAGNOSTICO DO LOCALIZADOR DE PLACAS ===")
    out(f"Python:      {sys.version.split()[0]}  ({platform.architecture()[0]}, {platform.system()} {platform.release()})")
    out(f"Executavel:  {sys.executable}")
    if sys.version_info < (3, 8):
        out("  !! Python antigo demais. Instale o Python 3.12 (python.org).")
    elif sys.version_info >= (3, 13):
        out("  Aviso: Python 3.13 ou mais novo. Alguns pacotes (onnxruntime, opencv) podem nao ter versao pronta; "
            "o Python 3.12 e o mais seguro.")
    if "WindowsApps" in sys.executable:
        out("  Aviso: este e o Python da Microsoft Store. Prefira o de python.org (marque 'Add python.exe to PATH').")

    if sys.platform.startswith("win"):
        try:
            r = subprocess.run(["py", "-0p"], capture_output=True, text=True, timeout=10)
            if r.stdout.strip():
                out("\nPythons instalados (py -0p):\n  " + r.stdout.strip().replace("\n", "\n  "))
        except Exception:
            pass

    out("\n--- Componentes ESSENCIAIS (sem eles o programa nem abre) ---")
    essential_ok = True
    for mod, label in (("tkinter", "tkinter"), ("PIL", "pillow"), ("PIL.ImageTk", "pillow + tkinter"),
                       ("PIL.ImageGrab", "pillow (captura de tela)"), ("numpy", "numpy")):
        ok, info = check(mod, label)
        essential_ok &= ok
        out(f"  [{'OK' if ok else 'FALHOU'}] {label:26} {info}")
    ok, info = tk_window_test()
    essential_ok &= ok
    out(f"  [{'OK' if ok else 'FALHOU'}] {'abrir uma janela':26} {info}")

    out("\n--- Componentes que dao os recursos (o programa abre sem eles, mas com limites) ---")
    optional_missing = []
    for mod, label, extra in (("cv2", "opencv-python", cv2_note), ("onnxruntime", "onnxruntime", None),
                              ("rapidocr_onnxruntime", "rapidocr-onnxruntime (OCR)", None),
                              ("rapidocr", "rapidocr (OCR novo)", None),
                              ("fast_alpr", "fast-alpr (leitor de placas)", None),
                              ("pyautogui", "pyautogui (passar fotos/baixar)", None),
                              ("pynput", "pynput (so fora do Windows)", None)):
        ok, info = check(mod, label, extra)
        out(f"  [{'OK' if ok else '--'}] {label:34} {info}")
        if not ok and mod not in ("rapidocr_onnxruntime", "rapidocr", "pynput"):
            optional_missing.append(label)
    ok_old, _ = check("rapidocr_onnxruntime", "")
    ok_new, _ = check("rapidocr", "")
    if not (ok_old or ok_new):
        optional_missing.append("rapidocr")

    out("\n--- Arquivos do programa ---")
    err = os.path.join(folder, "erro_inicial.txt")
    if os.path.exists(err):
        out(f"  Ha um erro anterior registrado em {err}:")
        try:
            with open(err, encoding="utf-8") as f:
                out("    " + f.read().strip().replace("\n", "\n    "))
        except OSError:
            pass
    cfg = os.path.join(folder, "configuracao.json")
    if os.path.exists(cfg):
        try:
            with open(cfg, encoding="utf-8") as f:
                json.load(f)
            out("  configuracao.json: valida")
        except Exception as e:
            out(f"  configuracao.json: DANIFICADA ({e}). Renomeie ou apague este arquivo: {cfg}")
    else:
        out("  configuracao.json: ainda nao existe (normal na primeira vez)")

    out("\n=== RESULTADO ===")
    exe = f'"{sys.executable}"'
    if essential_ok:
        out("O Python tem o essencial para abrir o programa.")
        out("Se mesmo assim ele nao abre, rode no Prompt de Comando para ver o erro:")
        out(f"    {exe} localizador_placas.py")
    else:
        out("Falta algo ESSENCIAL (itens FALHOU acima). Como resolver:")
        out("  - tkinter FALHOU: reinstale o Python de python.org e deixe marcada a opcao 'tcl/tk and IDLE'.")
        out("  - pillow/numpy FALHOU: rode")
        out(f"        {exe} -m pip install --upgrade pillow numpy")
        out("  - se o Python for muito novo (3.13+), instale o Python 3.12 e rode o programa com ele:")
        out("        py -3.12 localizador_placas.py")
    if optional_missing:
        out("\nPara ter todos os recursos, instale (no mesmo Python):")
        out(f"    {exe} -m pip install --upgrade opencv-python rapidocr onnxruntime pyautogui \"fast-alpr[onnx]\"")
        out("Se aparecer erro com o cv2 depois disso (opencv-python e opencv-python-headless juntos):")
        out(f"    {exe} -m pip uninstall -y opencv-python opencv-python-headless")
        out(f"    {exe} -m pip install opencv-python")

    for path in (os.path.join(os.getcwd(), "diagnostico.txt"), os.path.join(folder, "diagnostico.txt")):
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(LINES) + "\n")
            out(f"\n(relatorio salvo em {path})")
            break
        except OSError:
            continue


if __name__ == "__main__":
    try:
        main()
    except Exception:
        out(traceback.format_exc())
    try:
        input("\nPressione Enter para fechar...")
    except Exception:
        pass
