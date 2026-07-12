#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
provision_models.py —— 离线会议转写管线 · 一键安装配置脚本
============================================================
在「联网的 provisioning 机器」上运行一次，把本方案所需的一切准备就绪：
  <workdir>/.venv/       隔离 Python 环境（torch / funasr / speechbrain …）
  <workdir>/models/
      sensevoice/  fsmn-vad/  ecapa/  punc/   真实权重（已解软链、已扁平化）
ECAPA 的 hyperparams.yaml 会被改写为本机绝对路径（离线可加载）。

随后把整个 <workdir> 拷贝到「离线的目标机器（客户内网 / 隔离机 / 笔记本）」，
目标机上只需 `python3 provision_models.py --skip-deps --skip-venv --no-download`
做一遍离线校验（或直接用里面的 .venv 跑 offline_transcribe.py）。

用法：
  # 1) 联网机器上一键准备（脚本同级目录建 .venv + models/）
  python3 provision_models.py

  # 2) 指定工作目录 / 用系统 python3 建 venv / 服务器上装 CPU 版 torch 省流量
  python3 provision_models.py --workdir /opt/meeting --python /usr/bin/python3 --cpu-torch

  # 3) 模型已存在时只做离线校验（不重复下载、不重装依赖）
  python3 provision_models.py --skip-deps --skip-venv --no-download

  # 4) 打包 models/ 供离线传输（venv 含平台相关二进制，不要打包，目标机自行建）
  python3 provision_models.py --pack models.tar.gz

设计要点（全部是踩过的坑，脚本已内置规避）：
  * 用 modelscope / huggingface 的 snapshot_download 而非 AutoModel：
    直接拿到「已经扁平化」的快照目录，避开了 AutoModel 缓存里的
    snapshots/<hash>/ 嵌套层（之前手动 cp 后要再扁平化一次）。
  * cp 用 -RL 解引用软链：modelscope 缓存是软链，直接 cp -R 会断成死链。
  * ECAPA 的 hyperparams.yaml 写死远程引用，必须改成「本地绝对路径」，
    否则离线 / 换目录后 SpeechBrain 加载会去联网或被相对路径坑。
  * 离线校验时强制 MODELSCOPE_OFFLINE / HF_HUB_OFFLINE / TRANSFORMERS_OFFLINE=1，
    确认「断网也能加载」——这正是交付目标。
  * 设备自动选择：macOS 有 MPS 用 mps，其它平台回退 cpu（可用环境变量
    ASR_DEVICE 强制覆盖）。避免把 device="mps" 写死导致 Linux 上崩溃。
"""
import sys, os, argparse, subprocess, shutil, json, time, tempfile, wave

# ---------------------------------------------------------------------------
# 经实战验证的依赖版本（与可工作的 funasr-test venv 完全一致）
# ---------------------------------------------------------------------------
CORE_DEPS = [
    "torch==2.13.0", "torchaudio==2.11.0", "torch-complex==0.4.4",
    "numpy==2.4.6", "funasr==1.3.14", "modelscope==1.38.1",
    "huggingface_hub==1.23.0", "transformers==5.13.1", "speechbrain==1.1.0",
    "scikit-learn==1.9.0", "scipy==1.18.0", "soundfile==0.14.0",
    "jieba==0.42.1", "sentencepiece==0.2.1", "safetensors==0.8.0",
    "tokenizers==0.22.2", "PyYAML==6.0.3", "HyperPyYAML==1.2.3",
    "omegaconf==2.3.1", "hydra-core==1.3.4", "kaldiio==2.18.1",
    "editdistance==0.8.1", "regex==2026.7.10", "tqdm==4.68.4",
    "filelock==3.29.7", "fsspec==2026.6.0", "tiktoken==0.13.0",
    "rich==15.0.0", "networkx==3.6.1", "joblib==1.5.3",
    "threadpoolctl==3.6.0", "jaconv==0.5.0", "jamo==0.4.1",
    "mdurl==0.1.2", "antlr4-python3-runtime==4.9.3", "decorator==5.3.1",
]

# 4 个模型：id + 本地目录名 + 下载来源
MODELS = {
    "sensevoice": {"id": "iic/SenseVoiceSmall",
                   "hub": "modelscope", "dir": "sensevoice"},
    "fsmn-vad":   {"id": "iic/speech_fsmn_vad_zh-cn-16k-common-pytorch",
                   "hub": "modelscope", "dir": "fsmn-vad"},
    "punc":       {"id": "iic/punc_ct-transformer_cn-en-common-vocab471067-large",
                   "hub": "modelscope", "dir": "punc"},
    "ecapa":      {"id": "speechbrain/spkrec-ecapa-voxceleb",
                   "hub": "hf",         "dir": "ecapa"},
}


def log(s):
    print(s, flush=True)


def run(cmd, env=None, check=True):
    e = dict(os.environ)
    if env:
        e.update(env)
    r = subprocess.run(cmd, env=e, capture_output=True, text=True)
    if check and r.returncode != 0:
        log("  ✗ 命令失败: " + " ".join(cmd))
        log("  stderr: " + (r.stderr or "")[-1500:])
        sys.exit(1)
    return r


def detect_device():
    if os.environ.get("ASR_DEVICE"):
        return os.environ["ASR_DEVICE"]
    try:
        import torch
        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return "mps"
    except Exception:
        pass
    return "cpu"


def create_venv(python, venv_dir):
    if os.path.isdir(venv_dir) and os.path.isfile(os.path.join(venv_dir, "bin", "python")):
        log(f"[venv] 已存在，复用: {venv_dir}")
        return
    log(f"[venv] 用 {python} 创建 -> {venv_dir}")
    run([python, "-m", "venv", venv_dir])
    # 升级 pip / wheel 以免旧版装不上新版 torch
    py = os.path.join(venv_dir, "bin", "python")
    run([py, "-m", "pip", "install", "-U", "pip", "wheel", "setuptools"])


def venv_python(workdir):
    return os.path.join(workdir, ".venv", "bin", "python")


def install_deps(py, cpu_torch):
    log("[deps] 安装依赖（首次约需几分钟，取决于网络）…")
    extra = []
    if cpu_torch:
        extra = ["--index-url", "https://download.pytorch.org/whl/cpu"]
        log("       （CPU-only torch，使用 pytorch CPU 索引，省流量）")
    # 分两批：torch 系列可能走专用索引，其余走默认
    torch_like = [d for d in CORE_DEPS if d.split("==")[0] in
                  ("torch", "torchaudio", "torch-complex")]
    others = [d for d in CORE_DEPS if d not in torch_like]
    if cpu_torch:
        run([py, "-m", "pip", "install", *extra, *torch_like])
    else:
        run([py, "-m", "pip", "install", *torch_like])
    run([py, "-m", "pip", "install", *others])


def download_model(py, key, workdir):
    """返回下载好的快照目录（已扁平化）。用 snapshot_download 避免嵌套层。"""
    spec = MODELS[key]
    log(f"[dl] {key} <- {spec['id']} ({spec['hub']})")
    payload = json.dumps({"key": key, "spec": spec})
    code = (
        "import os, sys, json\n"
        "data = json.loads(" + json.dumps(payload) + ")\n"
        "key = data['key']; spec = data['spec']\n"
        "try:\n"
        "    if spec['hub'] == 'modelscope':\n"
        "        try:\n"
        "            from modelscope import snapshot_download\n"
        "        except Exception:\n"
        "            from modelscope.hub.snapshot_download import snapshot_download\n"
        "        p = snapshot_download(spec['id'])\n"
        "    else:\n"
        "        from huggingface_hub import snapshot_download\n"
        "        p = snapshot_download(spec['id'])\n"
        "    print(json.dumps({'path': p}))\n"
        "except Exception as e:\n"
        "    print('ERR', repr(e), file=sys.stderr); sys.exit(2)\n"
    )
    r = run([py, "-c", code])
    return json.loads(r.stdout.strip().splitlines()[-1])["path"]


def flatten_if_needed(src):
    """若快照里还有 snapshots/<hash>/ 嵌套层，把内容提到 src 顶层。"""
    snap = os.path.join(src, "snapshots")
    if os.path.isdir(snap):
        subs = [d for d in os.listdir(snap)
                if os.path.isdir(os.path.join(snap, d))]
        if subs:
            inner = os.path.join(snap, subs[0])
            for name in os.listdir(inner):
                s = os.path.join(inner, name)
                d = os.path.join(src, name)
                if os.path.isdir(s) and not os.path.exists(d):
                    shutil.move(s, d)
                elif not os.path.exists(d):
                    shutil.move(s, d)
            shutil.rmtree(snap, ignore_errors=True)


def place_model(snapshot_dir, dest_dir):
    """cp -RL 解软链后落到 dest_dir（幂等：先清后拷）。"""
    os.makedirs(dest_dir, exist_ok=True)
    # 清空目标（保留目录本身）
    for name in os.listdir(dest_dir):
        p = os.path.join(dest_dir, name)
        if os.path.isdir(p):
            shutil.rmtree(p)
        else:
            os.remove(p)
    flatten_if_needed(snapshot_dir)
    # cp -RL <src>/. <dest> ：解引用软链，拿到真实文件
    run(["cp", "-RL", f"{snapshot_dir}/.", dest_dir])


def patch_ecapa(dest_dir):
    hp = os.path.join(dest_dir, "hyperparams.yaml")
    if not os.path.isfile(hp):
        log("  ⚠ 未找到 hyperparams.yaml，跳过 ECAPA 补丁")
        return
    txt = open(hp, encoding="utf-8").read()
    import re
    txt2 = re.sub(r"pretrained_path:\s*\S+", f"pretrained_path: {dest_dir}", txt)
    if txt2 != txt:
        open(hp, "w", encoding="utf-8").write(txt2)
        log(f"  ✓ ECAPA pretrained_path -> {dest_dir}")
    else:
        log("  · ECAPA pretrained_path 已是本地路径")


def verify_offline(py, workdir, device):
    """断网加载全部模型并跑一次前向，确认离线可用。"""
    log("[verify] 强制离线模式加载全部模型并跑前向…")
    payload = json.dumps({"workdir": workdir, "device": device})
    code = (
        "import os, sys, json, wave\n"
        "import numpy as np, torch\n"
        "from funasr import AutoModel\n"
        "from speechbrain.pretrained import EncoderClassifier\n"
        "data = json.loads(" + json.dumps(payload) + ")\n"
        "BASE = data['workdir']; device = data['device']\n"
        "errs = []\n"
        "try:\n"
        "    vad = AutoModel(model=os.path.join(BASE,'models','fsmn-vad'), disable_update=True)\n"
        "except Exception as e: errs.append('vad:'+repr(e))\n"
        "try:\n"
        "    asr = AutoModel(model=os.path.join(BASE,'models','sensevoice'), device=device, disable_update=True)\n"
        "except Exception as e: errs.append('asr:'+repr(e))\n"
        "try:\n"
        "    spk = EncoderClassifier.from_hparams(source=os.path.join(BASE,'models','ecapa'), run_opts={'device':'cpu'})\n"
        "except Exception as e: errs.append('ecapa:'+repr(e))\n"
        "try:\n"
        "    punc = AutoModel(model=os.path.join(BASE,'models','punc'), disable_update=True)\n"
        "except Exception as e: errs.append('punc:'+repr(e))\n"
        "sr=16000; n=sr*3\n"
        "wav=np.sin(2*np.pi*220*np.arange(n)/sr).astype(np.float32)\n"
        "tmp=os.path.join(BASE,'_verify_tmp.wav')\n"
        "with wave.open(tmp,'wb') as wf:\n"
        "    wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)\n"
        "    wf.writeframes((wav*32767).astype('<i2').tobytes())\n"
        "try:\n"
        "    segs=vad.generate(input=tmp, max_single_segment_time=30000)\n"
        "    if not segs or 'value' not in segs[0]: raise RuntimeError('vad empty')\n"
        "except Exception as e: errs.append('vad.run:'+repr(e))\n"
        "try:\n"
        "    r=asr.generate(input=[wav])[0]['text']\n"
        "except Exception as e: errs.append('asr.run:'+repr(e))\n"
        "try:\n"
        "    emb=spk.encode_batch(torch.from_numpy(wav).float().unsqueeze(0), torch.tensor([1.0]))[0]\n"
        "    assert emb.shape[1]==192\n"
        "except Exception as e: errs.append('ecapa.run:'+repr(e))\n"
        "try:\n"
        "    p=punc.generate(input='其实佢即系做紧但系 Request 量冇提升你见啦')[0]['text']\n"
        "except Exception as e: errs.append('punc.run:'+repr(e))\n"
        "try: os.remove(tmp)\n"
        "except Exception: pass\n"
        "print(json.dumps({'errors':errs}))\n"
    )
    r = run([py, "-c", code], env={"MODELSCOPE_OFFLINE": "1",
                                   "HF_HUB_OFFLINE": "1",
                                   "TRANSFORMERS_OFFLINE": "1"})
    out = r.stdout.strip().splitlines()[-1]
    res = json.loads(out)
    if res["errors"]:
        log("  ✗ 离线校验失败:")
        for e in res["errors"]:
            log("    - " + e)
        sys.exit(1)
    log("  ✓ 全部模型离线加载 + 前向通过（VAD / ASR / ECAPA-192d / ct-punc 均正常）")


def pack_models(workdir, out_tar):
    models = os.path.join(workdir, "models")
    if not os.path.isdir(models):
        log("✗ models/ 不存在，无法打包"); sys.exit(1)
    run(["tar", "-czf", out_tar, "-C", workdir, "models"])
    log(f"✓ 已打包（仅权重，不含平台相关 venv）: {out_tar}")
    log("  目标机解压后执行: python3 provision_models.py --skip-deps --skip-venv --no-download")


def main():
    ap = argparse.ArgumentParser(description="离线会议转写管线 一键安装配置")
    ap.add_argument("--workdir", default=os.path.dirname(os.path.abspath(__file__)),
                    help="工作目录，.venv 与 models/ 将建在这里（默认：脚本同级）")
    ap.add_argument("--python", default="python3",
                    help="用于创建 venv 的基解释器（默认 python3）")
    ap.add_argument("--models", default="sensevoice,fsmn-vad,ecapa,punc",
                    help="要准备的模型，逗号分隔；默认全部")
    ap.add_argument("--cpu-torch", action="store_true",
                    help="安装 CPU-only 版 torch（服务器/无 GPU 机器省流量）")
    ap.add_argument("--skip-venv", action="store_true", help="不创建 venv，用当前 python")
    ap.add_argument("--skip-deps", action="store_true", help="不安装依赖")
    ap.add_argument("--no-download", action="store_true", help="不下载模型（模型已存在时）")
    ap.add_argument("--no-verify", action="store_true", help="跳过离线校验")
    ap.add_argument("--pack", metavar="FILE", help="打包 models/ 到指定 tar.gz 后退出")
    args = ap.parse_args()

    workdir = os.path.abspath(args.workdir)
    os.makedirs(workdir, exist_ok=True)
    device = detect_device()
    log(f"== provision_models == workdir={workdir}  device={device}  python={args.python}")

    # 若需建 venv 且当前不在 venv 内，则建好后「重执行自身」进入 venv
    if not args.skip_venv and sys.prefix == sys.base_prefix:
        create_venv(args.python, os.path.join(workdir, ".venv"))
        new_argv = [venv_python(workdir), os.path.abspath(__file__)] + sys.argv[1:]
        # 去掉 --python（进入 venv 后无意义），加 --skip-venv
        new_argv = [a for a in new_argv if not a.startswith("--python")]
        new_argv.append("--skip-venv")
        run(new_argv)
        return

    py = sys.executable if args.skip_venv else venv_python(workdir)

    if not args.skip_deps:
        install_deps(py, args.cpu_torch)
    else:
        log("[deps] 跳过依赖安装")

    if args.pack:
        pack_models(workdir, args.pack)
        return

    if not args.no_download:
        wanted = [m.strip() for m in args.models.split(",") if m.strip()]
        for key in wanted:
            if key not in MODELS:
                log(f"  ⚠ 未知模型 {key}，跳过"); continue
            snap = download_model(py, key, workdir)
            dest = os.path.join(workdir, "models", MODELS[key]["dir"])
            place_model(snap, dest)
            if key == "ecapa":
                patch_ecapa(dest)
            log(f"  ✓ {key} -> {dest}")
    else:
        log("[dl] 跳过模型下载（--no-download）")
        # 即便跳过下载，也确保 ECAPA yaml 指向本机路径
        ecapa_dir = os.path.join(workdir, "models", "ecapa")
        if os.path.isdir(ecapa_dir):
            patch_ecapa(ecapa_dir)

    if not args.no_verify:
        verify_offline(py, workdir, device)
    else:
        log("[verify] 跳过离线校验")

    log("== 完成 ==")
    log(f"  模型目录: {os.path.join(workdir, 'models')}")
    log(f"  运行转写: {py} offline_transcribe.py <音频文件>")
    if args.no_download:
        log("  （本次仅校验；若要从零准备请去掉 --no-download 在联网环境重跑）")


if __name__ == "__main__":
    main()
