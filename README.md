# Localizador de Placas (License Plate Finder)

[Português](#português) | [English](#english)

---

# Português

Programa leve para Windows (Python + Tkinter) que encontra fotos de placas específicas (formato brasileiro) em meio a muitas imagens. Você informa uma lista de placas e o programa varre uma pasta local ou passa as fotos abertas na tela (por exemplo no Google Drive / Google Fotos), listando, agrupando e salvando apenas as fotos que correspondem.

Foi criado para o dia a dia de uma empresa de reboque / assistência 24 horas, em que é preciso conferir centenas de fotos contra uma pequena lista de placas solicitadas. A interface do programa está em português do Brasil.

## Recursos

- **Duas fontes**
  - **Pasta local** (inclusive pastas sincronizadas com o Google Drive).
  - **Varredura da tela**: você deixa uma foto aberta no visualizador; o programa lê a imagem, baixa a foto original somente se ela corresponder e aperta a seta do teclado para ir à próxima.
- **Somente as placas solicitadas**: digite as placas procuradas; todas as outras são ignoradas.
- **Data limite**: a varredura lê a data exibida pelo visualizador (ou o EXIF) e para quando passa do limite escolhido.
- **Resultados agrupados por placa e ordenados por data**, com nome de arquivo editável para cada foto (duplicados recebem `-1`, `-2`, ...).
- **Agrupamento do mesmo carro**: fotos que vêm logo após uma foto correspondente (lataria, painel, carro sem placa visível) no mesmo dia podem entrar no mesmo grupo. O programa prefere listar fotos parecidas a deixar uma de fora; você exclui manualmente as erradas.
- **Adição manual**: um atalho (padrão: `0` do teclado numérico) adiciona a foto que está na tela.
- **Mover fotos entre grupos** e excluir fotos da lista.
- **Direção da varredura configurável** (da mais nova para a mais antiga por padrão, ou o contrário) e **parar após N fotos iguais**.
- **Salvar os resultados** em uma pasta de sua escolha.
- **Configuração, histórico e relatório de "não encontradas" salvos**: a última configuração é restaurada ao abrir e as placas pedidas que não foram achadas são informadas.
- **Documento compartilhado**: histórico e placas pendentes ficam em um arquivo JSON que outras cópias do programa podem ler e mesclar (gravação segura com arquivo de trava).

## Como as placas são lidas

- Motores de OCR: [RapidOCR](https://github.com/RapidAI/RapidOCR) (ONNX Runtime), com `pytesseract` opcional como reserva, e [fast-alpr](https://github.com/ankandrew/fast-alpr) (detector de placas YOLO + OCR específico para placas).
- Variações da imagem para casos difíceis (sombra, placa amassada, ângulo, pouca nitidez): realce de contraste (CLAHE), nitidez, pequenas rotações e inclinações, e detecção em blocos.
- Níveis de precisão selecionáveis (rápida / normal / máxima).
- Comparação aproximada com tolerância configurável (0 a 2 caracteres), considerando confusões comuns como `0/O`, `1/I`, `5/S`, `8/B`.
- Similaridade de cena (histograma de cores, ORB e SIFT) para decidir se uma foto seguinte mostra o mesmo carro.

## Requisitos

- Windows 10 ou 11
- **Python 3.12** (versões mais novas, como 3.13 ou superior, podem não ter pacotes prontos para algumas dependências)
- Acesso à internet na primeira execução (para instalar os pacotes e baixar os modelos de detecção/OCR)

Pacotes Python (instalados automaticamente pelo `.bat`):
`pillow`, `numpy`, `opencv-python`, `rapidocr` (ou `rapidocr-onnxruntime`), `onnxruntime`, `pyautogui`, `fast-alpr[onnx]`

## Instalação e uso

1. Instale o Python 3.12 em [python.org](https://www.python.org/downloads/) (marque **Add python.exe to PATH**).
2. Coloque `abrir_localizador.bat`, `localizador_placas.py` e `diagnostico_localizador.py` na mesma pasta.
3. Dê dois cliques em **`abrir_localizador.bat`**.

Na primeira vez, o `.bat` cria um ambiente virtual (`venv_localizador`), instala os componentes e baixa os modelos. Depois disso, ele só abre o programa.

Opções do `.bat` (execute em um Prompt de Comando):

| Comando | O que faz |
| --- | --- |
| `abrir_localizador.bat` | Prepara tudo uma única vez e abre o programa |
| `abrir_localizador.bat /reparar` | Verifica novamente e repara os componentes |
| `abrir_localizador.bat /refazer` | Recria o ambiente virtual do zero |
| `abrir_localizador.bat /console` | Abre o programa com console para ver erros |

Se o programa não abrir, execute:

```
python diagnostico_localizador.py
```

Ele mostra a versão do Python, quais pacotes estão instalados ou com problema, se o Tkinter abre uma janela e se o arquivo de configuração é válido.

## Fluxo básico

1. Digite as **placas solicitadas** (uma por linha ou separadas por espaço/vírgula).
2. Escolha a **fonte** (pasta ou tela) e a **data limite**.
3. Na varredura da tela: abra a primeira foto no visualizador, dê zoom até a placa ficar legível e a data ficar visível, e inicie a varredura. Não mexa no mouse/teclado enquanto ela roda (levar o mouse a um canto da tela aciona a trava de segurança do `pyautogui` e interrompe).
4. Revise a lista agrupada, edite os nomes dos arquivos, mova ou exclua itens.
5. **Salve** as fotos em uma pasta.

## Onde os dados ficam

Tudo o que o programa gera fica no seu computador, em `%APPDATA%\LocalizadorPlacas`:

- `configuracao.json`: última configuração
- `historico.jsonl`: histórico das execuções e resultados
- `placas_compartilhado.json`: histórico e placas pendentes compartilhados
- `erro_inicial.txt`, `diagnostico.txt`: registros para solução de problemas

Esses arquivos contêm placas reais e nomes de arquivos. **Não os envie ao GitHub nem os compartilhe publicamente.** O `.gitignore` do repositório já os exclui, junto com fotos, logs e o ambiente virtual.

## Privacidade e uso responsável

A placa de um veículo é dado pessoal em muitos países (no Brasil, sob a LGPD). Use a ferramenta apenas com fotos que você tem direito de tratar, mantenha os resultados privados e não publique fotos nem números de placas. O código deste repositório não contém dados pessoais, credenciais nem placas reais.

## Limitações

- A precisão do OCR depende da qualidade da foto; placas muito borradas, escuras ou em ângulo extremo ainda podem passar. Aumentar o nível de precisão e a tolerância ajuda, ao custo de velocidade.
- A varredura da tela depende do layout do visualizador (seta para avançar, data visível) e de o navegador baixar os arquivos em uma pasta conhecida.
- Testado somente no Windows. A automação de tela e os atalhos usam APIs do Windows.

## Licença

Escolha uma licença (por exemplo, MIT) e informe aqui antes de tornar o repositório público.

---

# English

A lightweight Windows desktop tool (Python + Tkinter) that finds photos of specific license plates (Brazilian format) among a large set of pictures. Give it a list of plates and it will either scan a local folder or flip through photos open on your screen (for example in Google Drive / Google Photos), then list, group and save only the photos that match.

It was built for a vehicle towing / roadside assistance workflow, where hundreds of photos have to be checked against a short list of requested plates. The user interface is in Brazilian Portuguese.

## Features

- **Two sources**
  - **Local folder** (including folders synced with Google Drive).
  - **Screen scan**: you keep a photo open in the viewer; the program reads it, downloads the original photo only if it matches, and presses the arrow key to go to the next one.
- **Requested plates only**: type the plates you are looking for; every other plate is ignored.
- **Date limit**: the scan reads the date shown by the viewer (or EXIF) and stops when it passes the limit you chose.
- **Results grouped by plate and sorted by date**, with an editable file name per photo (duplicates get `-1`, `-2`, ...).
- **Same-car grouping**: photos that follow a matching photo (bodywork, dashboard, car without a visible plate) on the same day can be added to the same group. The program prefers listing look-alikes over missing a photo; you can delete wrong ones manually.
- **Manual add**: a hotkey (default: numeric keypad `0`) adds the photo currently on screen.
- **Move photos between groups** and delete photos from the list.
- **Configurable scan direction** (newest to oldest by default, or the opposite) and **stop after N identical photos**.
- **Save results** to a folder of your choice.
- **Saved settings, history and "not found" report**: the last configuration is restored on start, and plates that were requested but not found are reported.
- **Shared document**: history and pending plates are stored in a JSON file that other copies of the program can read and merge (safe concurrent writes with a lock file).

## How plates are read

- OCR engines: [RapidOCR](https://github.com/RapidAI/RapidOCR) (ONNX Runtime) with an optional `pytesseract` fallback, plus [fast-alpr](https://github.com/ankandrew/fast-alpr) (YOLO plate detector + plate-specific OCR).
- Image variants for hard cases (shadows, dents, angled plates, low sharpness): contrast enhancement (CLAHE), sharpening, small rotations and shears, and tiled detection.
- Selectable precision levels (fast / normal / maximum).
- Fuzzy matching with a configurable tolerance (0-2 characters) that accounts for common confusions such as `0/O`, `1/I`, `5/S`, `8/B`.
- Scene similarity (colour histogram, ORB and SIFT feature matching) to decide whether a following photo shows the same car.

## Requirements

- Windows 10 or 11
- **Python 3.12** (newer versions such as 3.13+ may not have wheels for some dependencies)
- Internet access on first run (to install packages and download the detection/OCR models)

Python packages (installed automatically by the launcher):
`pillow`, `numpy`, `opencv-python`, `rapidocr` (or `rapidocr-onnxruntime`), `onnxruntime`, `pyautogui`, `fast-alpr[onnx]`

## Installation and usage

1. Install Python 3.12 from [python.org](https://www.python.org/downloads/) (tick **Add python.exe to PATH**).
2. Put `abrir_localizador.bat`, `localizador_placas.py` and `diagnostico_localizador.py` in the same folder.
3. Double-click **`abrir_localizador.bat`**.

On the first run the launcher creates a virtual environment (`venv_localizador`), installs the components and downloads the models. After that it only opens the program.

Launcher options (run from a command prompt):

| Command | What it does |
| --- | --- |
| `abrir_localizador.bat` | Prepares everything once, then opens the program |
| `abrir_localizador.bat /reparar` | Re-checks and repairs the components |
| `abrir_localizador.bat /refazer` | Rebuilds the virtual environment from scratch |
| `abrir_localizador.bat /console` | Opens the program with a console to see errors |

If the program does not open, run:

```
python diagnostico_localizador.py
```

It reports the Python version, which packages are installed or broken, whether Tkinter can open a window and whether the configuration file is valid.

## Basic workflow

1. Type the **requested plates** (one per line or separated by spaces/commas).
2. Choose the **source** (folder or screen) and the **date limit**.
3. For screen scan: open the first photo in the viewer, zoom so the plate is readable and the date is visible, then start the scan. Do not touch the mouse/keyboard while it runs (move the mouse to a screen corner to trigger the `pyautogui` fail-safe and stop).
4. Review the grouped list, edit file names, move or delete entries.
5. **Save** the photos to a folder.

## Where data is stored

Everything the program generates stays on your computer, in `%APPDATA%\LocalizadorPlacas`:

- `configuracao.json`: last settings
- `historico.jsonl`: history of runs and results
- `placas_compartilhado.json`: shared history and pending plates
- `erro_inicial.txt`, `diagnostico.txt`: troubleshooting logs

These files contain real plate numbers and file names. **Do not commit them or share them publicly.** The repository's `.gitignore` already excludes them, along with photos, logs and the virtual environment.

## Privacy and responsible use

License plates are personal data in many jurisdictions (for example under Brazil's LGPD). Use this tool only on photos you are legally allowed to process, keep results private, and do not publish photos or plate numbers. The code in this repository contains no personal data, credentials or real plates.

## Limitations

- OCR accuracy depends on photo quality; very blurry, dark or heavily angled plates may still be missed. Raising the precision level and the fuzzy tolerance helps at the cost of speed.
- Screen scanning depends on the viewer's layout (arrow key to advance, date visible on screen) and on the browser downloading files to a known folder.
- Tested on Windows only. The screen automation and hotkeys rely on Windows APIs.

## License

Add a license of your choice here (for example MIT) before making the repository public.
