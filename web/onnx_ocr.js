/**
 * 브라우저 내장 ONNX OCR 엔진 (onnxruntime-web + PaddleOCR, 100% 상대 경로)
 * - 사진은 서버로 전송되지 않고 사용자 브라우저 안에서만 추론됩니다.
 * - 상대 경로 기준:
 *     ./tools/onnx/ort.min.js        (onnxruntime-web 브라우저 번들)
 *     ./tools/onnx/ort-wasm*.wasm    (WASM 런타임, numThreads=1로 Vercel 기본 헤더에서 즉시 동작)
 *     ./tools/onnx/det.onnx          (PaddleOCR DBNet 텍스트 검출 모델)
 *     ./tools/onnx/rec.onnx          (PaddleOCR 한국어 텍스트 인식 모델)
 *     ./tools/onnx/korean_dict.txt   (한국어 문자 사전)
 */
(function () {
  const BASE_REL = "./tools/onnx/";
  const REQUIRED_PATHS = [
    "./tools/onnx/ort.min.js",
    "./tools/onnx/det.onnx",
    "./tools/onnx/rec.onnx",
    "./tools/onnx/korean_dict.txt",
  ];

  // DBNet 검출 파라미터 (메뉴판 실사 최적화)
  const DET_MAX_SIDE = 960;
  const DET_THRESH = 0.3;
  const DET_BOX_THRESH = 0.5;
  const DET_UNCLIP_RATIO = 1.65;
  const DET_MIN_BOX_SIZE = 4;

  // PaddleOCR 인식 기본 높이 (PP-OCRv3/v4/v5 = 48)
  const DEFAULT_REC_HEIGHT = 48;
  const REC_MAX_WIDTH = 1024;
  const MAX_BOXES = 80;

  let loadPromise = null;
  let cachedState = null;

  function relUrl(relPath) {
    return new URL(relPath, document.baseURI).href;
  }

  async function checkFiles() {
    const missing = [];
    for (const p of REQUIRED_PATHS) {
      try {
        const res = await fetch(relUrl(p), { method: "HEAD", cache: "no-store" });
        if (!res.ok) missing.push(p.replace(/^\.\//, ""));
      } catch (_) {
        missing.push(p.replace(/^\.\//, ""));
      }
    }
    return {
      ready: missing.length === 0,
      missing,
      total: REQUIRED_PATHS.length,
      present: REQUIRED_PATHS.length - missing.length,
    };
  }

  function loadOrtScript() {
    return new Promise((resolve, reject) => {
      if (window.ort) {
        resolve();
        return;
      }
      const script = document.createElement("script");
      script.src = relUrl("./tools/onnx/ort.min.js");
      script.onload = () => {
        if (window.ort) resolve();
        else reject(new Error("ort.min.js 로드 후 window.ort 객체를 찾을 수 없습니다."));
      };
      script.onerror = () => reject(new Error("tools/onnx/ort.min.js 파일을 불러올 수 없습니다."));
      document.head.appendChild(script);
    });
  }

  function parseDict(text) {
    // PaddleOCR CTC 사전 규칙: index 0 = blank(""), 1..N = 사전 문자, N+1 = space(" ")
    const chars = String(text || "")
      .replace(/^\uFEFF/, "")
      .split(/\r?\n/)
      .map((line) => line.replace(/\r$/, ""))
      .filter((line) => line.length > 0);
    return ["", ...chars, " "];
  }

  async function initEngine(onProgress) {
    if (cachedState) return { state: cachedState, reused: true, init_ms: 0 };
    if (!loadPromise) {
      loadPromise = (async () => {
        const t0 = performance.now();
        if (onProgress) onProgress("loading", 5);
        await loadOrtScript();

        const ort = window.ort;
        if (ort.env && ort.env.wasm) {
          ort.env.wasm.wasmPaths = relUrl(BASE_REL);
          // Vercel 기본 응답 헤더(COOP/COEP 미설정)에서도 SharedArrayBuffer 오류 없이 안정 동작
          ort.env.wasm.numThreads = 1;
          ort.env.wasm.simd = true;
        }

        const sessionOpts = {
          executionProviders: ["wasm"],
          graphOptimizationLevel: "all",
        };

        if (onProgress) onProgress("loading", 20);
        const dictRes = await fetch(relUrl("./tools/onnx/korean_dict.txt"));
        if (!dictRes.ok) throw new Error(`tools/onnx/korean_dict.txt 로드 실패 (HTTP ${dictRes.status})`);
        const dict = parseDict(await dictRes.text());

        if (onProgress) onProgress("loading", 45);
        const detSession = await ort.InferenceSession.create(relUrl("./tools/onnx/det.onnx"), sessionOpts);

        if (onProgress) onProgress("loading", 75);
        const recSession = await ort.InferenceSession.create(relUrl("./tools/onnx/rec.onnx"), sessionOpts);

        // 인식 모델의 고정 입력 높이가 32면 자동 반영, 동적이면 48 사용
        let recHeight = DEFAULT_REC_HEIGHT;
        try {
          const meta = recSession.inputMetadata;
          const firstKey = recSession.inputNames[0];
          const dims = meta && meta[firstKey] && meta[firstKey].dimensions;
          if (Array.isArray(dims) && typeof dims[2] === "number" && dims[2] >= 16 && dims[2] <= 128) {
            recHeight = dims[2];
          }
        } catch (_) {}

        cachedState = {
          ort,
          dict,
          detSession,
          recSession,
          detInputName: detSession.inputNames[0],
          detOutputName: detSession.outputNames[0],
          recInputName: recSession.inputNames[0],
          recOutputName: recSession.outputNames[0],
          recHeight,
          initMs: Math.round((performance.now() - t0) * 10) / 10,
        };
        return cachedState;
      })();
      loadPromise.catch(() => { loadPromise = null; });
    }
    const st = await loadPromise;
    return { state: st, reused: false, init_ms: st.initMs };
  }

  // -------------------- 1단계: DBNet 텍스트 영역 검출 --------------------
  function makeDetTensor(srcCanvas, ort) {
    const sw = srcCanvas.width;
    const sh = srcCanvas.height;
    const ratio = Math.min(1, DET_MAX_SIDE / Math.max(sw, sh));
    const dw = Math.max(32, Math.round((sw * ratio) / 32) * 32);
    const dh = Math.max(32, Math.round((sh * ratio) / 32) * 32);

    const tmp = document.createElement("canvas");
    tmp.width = dw;
    tmp.height = dh;
    const ctx = tmp.getContext("2d", { willReadFrequently: true });
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, dw, dh);
    ctx.drawImage(srcCanvas, 0, 0, dw, dh);

    const rgba = ctx.getImageData(0, 0, dw, dh).data;
    const plane = dw * dh;
    const data = new Float32Array(3 * plane);
    // PaddleOCR / RapidOCR 표준 전처리: BGR 채널, mean=[0.485,0.456,0.406], std=[0.229,0.224,0.225]
    const inv255 = 1 / 255;
    for (let i = 0; i < plane; i++) {
      const o = i * 4;
      const r = rgba[o] * inv255;
      const g = rgba[o + 1] * inv255;
      const b = rgba[o + 2] * inv255;
      data[i] = (b - 0.485) / 0.229;
      data[plane + i] = (g - 0.456) / 0.224;
      data[2 * plane + i] = (r - 0.406) / 0.225;
    }
    return {
      tensor: new ort.Tensor("float32", data, [1, 3, dh, dw]),
      dw,
      dh,
      scaleX: sw / dw,
      scaleY: sh / dh,
    };
  }

  function extractBoxesFromProbMap(probData, W, H, scaleX, scaleY, origW, origH) {
    const size = W * H;
    const visited = new Uint8Array(size);
    const stack = new Int32Array(size);
    const boxes = [];

    for (let y = 0; y < H; y++) {
      const rowOff = y * W;
      for (let x = 0; x < W; x++) {
        const idx = rowOff + x;
        if (visited[idx] || probData[idx] <= DET_THRESH) continue;

        let sp = 0;
        stack[sp++] = idx;
        visited[idx] = 1;

        let minX = x, maxX = x, minY = y, maxY = y;
        let area = 0;
        let scoreSum = 0;

        while (sp > 0) {
          const cur = stack[--sp];
          const cy = (cur / W) | 0;
          const cx = cur - cy * W;
          area++;
          scoreSum += probData[cur];
          if (cx < minX) minX = cx;
          if (cx > maxX) maxX = cx;
          if (cy < minY) minY = cy;
          if (cy > maxY) maxY = cy;

          if (cx > 0) {
            const ni = cur - 1;
            if (!visited[ni] && probData[ni] > DET_THRESH) { visited[ni] = 1; stack[sp++] = ni; }
          }
          if (cx + 1 < W) {
            const ni = cur + 1;
            if (!visited[ni] && probData[ni] > DET_THRESH) { visited[ni] = 1; stack[sp++] = ni; }
          }
          if (cy > 0) {
            const ni = cur - W;
            if (!visited[ni] && probData[ni] > DET_THRESH) { visited[ni] = 1; stack[sp++] = ni; }
          }
          if (cy + 1 < H) {
            const ni = cur + W;
            if (!visited[ni] && probData[ni] > DET_THRESH) { visited[ni] = 1; stack[sp++] = ni; }
          }
        }

        const bw = maxX - minX + 1;
        const bh = maxY - minY + 1;
        if (bw < DET_MIN_BOX_SIZE || bh < DET_MIN_BOX_SIZE || area < 12) continue;

        const meanScore = scoreSum / area;
        if (meanScore < DET_BOX_THRESH) continue;

        // DBNet 축소 영역 복원(unclip): d = (area * unclip_ratio) / perimeter
        const boxArea = bw * bh;
        const perim = 2 * (bw + bh);
        const pad = (boxArea * DET_UNCLIP_RATIO) / perim;
        const padX = Math.max(2, pad * 1.05);
        const padY = Math.max(2, pad * 0.85);

        const x1 = Math.max(0, Math.floor((minX - padX) * scaleX));
        const y1 = Math.max(0, Math.floor((minY - padY) * scaleY));
        const x2 = Math.min(origW, Math.ceil((maxX + 1 + padX) * scaleX));
        const y2 = Math.min(origH, Math.ceil((maxY + 1 + padY) * scaleY));
        if (x2 - x1 >= 6 && y2 - y1 >= 6) {
          boxes.push({ x1, y1, x2, y2, w: x2 - x1, h: y2 - y1, cy: (y1 + y2) * 0.5, score: meanScore });
        }
      }
    }

    // 읽기 순서 정렬: 상단 -> 하단, 같은 줄 내에서는 좌 -> 우
    boxes.sort((a, b) => a.y1 - b.y1 || a.x1 - b.x1);
    const ordered = [];
    for (const box of boxes) {
      let placed = false;
      for (const row of ordered) {
        const ref = row[0];
        const minH = Math.min(ref.h, box.h);
        if (Math.abs(box.cy - ref.cy) <= minH * 0.55) {
          row.push(box);
          placed = true;
          break;
        }
      }
      if (!placed) ordered.push([box]);
    }
    ordered.forEach((row) => row.sort((a, b) => a.x1 - b.x1));
    return ordered.flat().slice(0, MAX_BOXES);
  }

  // -------------------- 2단계: PaddleOCR 한국어 텍스트 인식 --------------------
  function makeRecTensor(srcCanvas, box, recH, ort) {
    const aspect = box.w / Math.max(1, box.h);
    const recW = Math.max(32, Math.min(REC_MAX_WIDTH, Math.ceil(aspect * recH)));

    const crop = document.createElement("canvas");
    crop.width = recW;
    crop.height = recH;
    const ctx = crop.getContext("2d", { willReadFrequently: true });
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, recW, recH);
    ctx.drawImage(srcCanvas, box.x1, box.y1, box.w, box.h, 0, 0, recW, recH);

    const rgba = ctx.getImageData(0, 0, recW, recH).data;
    const plane = recW * recH;
    const data = new Float32Array(3 * plane);
    // PaddleOCR Rec 표준 전처리: BGR, (val / 255 - 0.5) / 0.5 = val / 127.5 - 1
    for (let i = 0; i < plane; i++) {
      const o = i * 4;
      data[i] = rgba[o + 2] / 127.5 - 1.0;
      data[plane + i] = rgba[o + 1] / 127.5 - 1.0;
      data[2 * plane + i] = rgba[o] / 127.5 - 1.0;
    }
    return new ort.Tensor("float32", data, [1, 3, recH, recW]);
  }

  function decodeCtc(outputTensor, dict) {
    const dims = outputTensor.dims;
    const data = outputTensor.data;
    if (!dims || dims.length < 3) return { text: "", conf: 0 };
    const steps = dims[1];
    const classes = dims[2];

    let text = "";
    let prevIdx = -1;
    let probSum = 0;
    let charCount = 0;

    for (let t = 0; t < steps; t++) {
      const off = t * classes;
      let bestIdx = 0;
      let bestVal = data[off];
      let minVal = bestVal;
      for (let c = 1; c < classes; c++) {
        const v = data[off + c];
        if (v > bestVal) { bestVal = v; bestIdx = c; }
        if (v < minVal) minVal = v;
      }

      if (bestIdx !== 0 && bestIdx !== prevIdx) {
        let prob = bestVal;
        // 일부 ONNX 모델이 Softmax 이전 logit을 출력하는 경우 확률로 변환
        if (bestVal > 1.001 || minVal < -0.001) {
          let sumExp = 0;
          for (let c = 0; c < classes; c++) sumExp += Math.exp(data[off + c] - bestVal);
          prob = sumExp > 0 ? 1 / sumExp : 0;
        }
        const ch = bestIdx < dict.length ? dict[bestIdx] : "";
        if (ch) {
          text += ch;
          probSum += Math.max(0, Math.min(1, prob));
          charCount++;
        }
      }
      prevIdx = bestIdx;
    }

    const cleaned = text.trim();
    const conf = charCount > 0 ? Math.round((probSum / charCount) * 1000) / 10 : 0;
    return { text: cleaned, conf };
  }

  const PRICE_TOKEN_RE = /^(?:₩|\\|KRW)?\s*\d{1,3}(?:[,.]\d{1,3})+\s*(?:원|₩|won)?$|^\d{4,6}\s*원?$/i;

  function groupIntoMenuLines(items) {
    // 같은 가로줄에 놓인 박스라도 2단 메뉴(넓은 간격)는 합치지 않고, 인접 조각이나 가격 토큰만 한 줄로 결합
    const lines = [];
    for (const item of items) {
      const prev = lines.length ? lines[lines.length - 1] : null;
      if (prev) {
        const minH = Math.min(prev.box.h, item.box.h);
        const sameRow = Math.abs(item.box.cy - prev.box.cy) <= minH * 0.55;
        const gap = item.box.x1 - prev.box.x2;
        const isPrice = PRICE_TOKEN_RE.test(item.text);
        if (sameRow && gap >= -minH * 0.5 && (gap <= minH * 2.2 || (isPrice && !PRICE_TOKEN_RE.test(prev.text)))) {
          prev.text = `${prev.text} ${item.text}`.trim();
          prev.conf = Math.min(prev.conf, item.conf);
          prev.box = {
            x1: Math.min(prev.box.x1, item.box.x1),
            y1: Math.min(prev.box.y1, item.box.y1),
            x2: Math.max(prev.box.x2, item.box.x2),
            y2: Math.max(prev.box.y2, item.box.y2),
            h: Math.max(prev.box.h, item.box.h),
            cy: (prev.box.cy + item.box.cy) * 0.5,
          };
          continue;
        }
      }
      lines.push({ text: item.text, conf: item.conf, box: item.box });
    }
    return lines;
  }

  async function recognize(canvas, onProgress) {
    const tTotal = performance.now();
    const { state, reused, init_ms } = await initEngine(onProgress);

    if (onProgress) onProgress("detecting", 0);
    const tDet = performance.now();
    const detPrep = makeDetTensor(canvas, state.ort);
    const detOutMap = await state.detSession.run({ [state.detInputName]: detPrep.tensor });
    const detTensor = detOutMap[state.detOutputName];
    const boxes = extractBoxesFromProbMap(
      detTensor.data,
      detPrep.dw,
      detPrep.dh,
      detPrep.scaleX,
      detPrep.scaleY,
      canvas.width,
      canvas.height
    );
    const det_ms = Math.round((performance.now() - tDet) * 10) / 10;

    if (!boxes.length) {
      return {
        lines: [],
        init_ms,
        det_ms,
        rec_ms: 0,
        total_ms: Math.round((performance.now() - tTotal) * 10) / 10,
        reused,
      };
    }

    const tRec = performance.now();
    const recognized = [];
    for (let i = 0; i < boxes.length; i++) {
      if (onProgress) onProgress("recognizing", Math.round(((i + 1) / boxes.length) * 100));
      const recTensor = makeRecTensor(canvas, boxes[i], state.recHeight, state.ort);
      const recOutMap = await state.recSession.run({ [state.recInputName]: recTensor });
      const { text, conf } = decodeCtc(recOutMap[state.recOutputName], state.dict);
      if (text) {
        recognized.push({ text, conf, box: boxes[i] });
      }
    }
    const rec_ms = Math.round((performance.now() - tRec) * 10) / 10;
    const lines = groupIntoMenuLines(recognized);

    return {
      lines,
      init_ms,
      det_ms,
      rec_ms,
      total_ms: Math.round((performance.now() - tTotal) * 10) / 10,
      reused,
    };
  }

  function preload() {
    initEngine().catch(() => {});
  }

  window.ONNX_OCR = {
    REQUIRED_PATHS,
    checkFiles,
    preload,
    recognize,
  };
})();
