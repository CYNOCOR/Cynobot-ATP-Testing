# Training Cynobot's Sri Lankan Female Voice (Free Google Colab T4 GPU)

This guide turns **45–90 minutes** of your female speaker's Sri Lankan English recordings into an on-device `.onnx` voice that runs with **$0 API cost** and **<80 ms latency** on your Debian 13 i7-9th-gen machine.

---

## Step 1 — Record & Prepare the Dataset (Local Machine)

1. Have one female speaker record `voice-training/recording_script_lk.txt` (plus extra IIT Q&As / conversational Sri Lankan English until you have **45–90 minutes** of clean speech) as 16-bit WAV files into `voice-training/raw_wavs/`.
2. Run the automated slicer & transcriber:
   ```bash
   python voice-training/prepare_dataset.py \
       --input-dir voice-training/raw_wavs \
       --output-dir voice-training/dataset
   ```
3. Open `voice-training/dataset/metadata.csv` and fix any spelling/punctuation mistakes (clean transcripts = non-robotic pronunciation!).
4. Zip the dataset and upload `dataset.zip` to Google Drive:
   ```bash
   cd voice-training && zip -r dataset.zip dataset/
   ```

---

## Step 2 — Fine-Tune on Google Colab (Free T4 GPU)

1. Open [Google Colab](https://colab.research.google.com/), select **Runtime → Change runtime type → T4 GPU**.
2. Mount Google Drive and unzip `dataset.zip`:
   ```python
   from google.colab import drive
   drive.mount('/content/drive')
   !unzip -q /content/drive/MyDrive/dataset.zip -d /content/
   ```
3. Install Piper training dependencies:
   ```bash
   !apt-get -qq install -y espeak-ng
   !git clone https://github.com/rhasspy/piper.git /content/piper
   %cd /content/piper/src/python
   !pip install -q -e .
   !./build_monotonic_align.sh
   ```
4. **Download a British Female `high` Base Checkpoint** (British `en-gb` phonetics are much closer to Sri Lankan English than `en-us`):
   - Download `en_GB-cori-high` (or `en_GB-alba-medium`) checkpoint `.ckpt` from Hugging Face `datasets/rhasspy/piper-checkpoints` into `/content/base.ckpt`.
5. **Preprocess (using `en-gb` phonemizer, 22,050 Hz):**
   ```bash
   !python3 -m piper_train.preprocess \
       --language en-gb \
       --input-dir /content/dataset \
       --output-dir /content/processed \
       --dataset-format ljspeech \
       --single-speaker \
       --sample-rate 22050
   ```
6. **Fine-Tune (save checkpoints directly to Google Drive so disconnects never lose progress):**
   ```bash
   !python3 -m piper_train \
       --dataset-dir /content/processed \
       --accelerator gpu --devices 1 \
       --batch-size 16 \
       --validation-split 0.05 \
       --num-test-examples 5 \
       --max-epochs 1200 \
       --resume_from_checkpoint /content/base.ckpt \
       --checkpoint-epochs 50 \
       --precision 32 \
       --default_root_dir /content/drive/MyDrive/cynobot_voice_ckpt
   ```
7. **Export to ONNX:**
   ```bash
   !python3 -m piper_train.export_onnx \
       /content/drive/MyDrive/cynobot_voice_ckpt/lightning_logs/version_0/checkpoints/last.ckpt \
       /content/drive/MyDrive/cynobot_lk.onnx
   !cp /content/processed/config.json /content/drive/MyDrive/cynobot_lk.onnx.json
   ```

---

## Step 3 — Deploy on Debian 13 (i7 9th Gen, 6c/12t, 16 GB RAM)

1. Copy `cynobot_lk.onnx` and `cynobot_lk.onnx.json` into `data/voices/` on the robot.
2. Install the hybrid local packages inside `.venv`:
   ```bash
   pip install piper-tts fastembed
   ```
3. Start the local Qwen2.5-3B LLM server pinned to **6 physical cores** (`~2.6 GB RAM`):
   ```bash
   llama-server \
       -m models/qwen2.5-3b-instruct-q4_k_m.gguf \
       --host 127.0.0.1 --port 8081 \
       --threads 6 --ctx-size 2048
   ```
4. Enable hybrid mode in `.env`:
   ```env
   VOICE_PIPELINE_MODE=hybrid
   LOCAL_TTS_BACKEND=piper
   LOCAL_TTS_MODEL=data/voices/cynobot_lk.onnx
   LOBBY_STT_MODEL=distil-large-v3
   LOBBY_STT_THREADS=4
   ```
5. Start Cynobot as usual (`./start-linux.sh`). Every FAQ & learned answer will now run locally at **$0 API cost** in your Sri Lankan female voice, and unknown complex questions will ask Gemini (text-only) and automatically learn the answer for next time!
