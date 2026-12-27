// Aether screen: a stage-sized display with a Screen/Terminal switch (top right, left of the command button).
// TurboWarp: Add extension > Custom extension > File, and tick "Run without sandbox".
// Frames: vm.runtime.aetherScreen.frame(rgba, width, height), rgba = width*height*4 bytes.
(function (Scratch) {
  "use strict";
  if (!Scratch.extensions.unsandboxed) throw new Error("Aether screen must run unsandboxed");
  const renderer = Scratch.vm.renderer;

  const root = document.createElement("div");
  root.style.cssText = "position:absolute;inset:0;width:100%;height:100%;pointer-events:none;";
  const panel = document.createElement("div");
  panel.style.cssText = "position:absolute;inset:0;background:#000;display:none;pointer-events:auto;";
  const canvas = document.createElement("canvas");
  canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;object-fit:contain;";
  const noSignal = document.createElement("div");
  noSignal.textContent = "No display signal yet";
  noSignal.style.cssText = "position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:#888;font:14px sans-serif;";
  const button = document.createElement("button");
  button.tabIndex = -1;
  button.style.cssText = "position:absolute;top:12px;right:84px;pointer-events:auto;font:12px sans-serif;" +
    "padding:3px 8px;border:1px solid #888;border-radius:4px;background:#222;color:#fff;cursor:pointer;";
  panel.append(canvas, noSignal);
  root.append(panel, button);

  let shown = false;
  function show(on) {
    shown = on;
    panel.style.display = on ? "block" : "none";
    button.textContent = on ? "Terminal" : "Screen";
  }
  // keep keyboard focus where it was, so typing Enter or Space never flips the switch
  button.addEventListener("mousedown", (e) => e.preventDefault());
  button.addEventListener("click", () => show(!shown));
  show(false);
  // "scale" starts at the stage's top left corner; "scale-centered" would start at its middle.
  renderer.addOverlay(root, "scale");

  function frame(rgba, width, height) {
    if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
    const pixels = new Uint8ClampedArray(rgba.subarray(0, width * height * 4)); // copy out of wasm memory
    canvas.getContext("2d").putImageData(new ImageData(pixels, width, height), 0, 0);
    noSignal.style.display = "none";
  }
  Scratch.vm.runtime.aetherScreen = { frame, show };

  class AetherScreen {
    getInfo() {
      return {
        id: "aetherScreen",
        name: "Aether Screen",
        blocks: [
          { opcode: "showScreen", blockType: Scratch.BlockType.COMMAND, text: "show screen" },
          { opcode: "showTerminal", blockType: Scratch.BlockType.COMMAND, text: "show terminal" },
          { opcode: "isShown", blockType: Scratch.BlockType.BOOLEAN, text: "screen shown?" },
        ],
      };
    }
    showScreen() { show(true); }
    showTerminal() { show(false); }
    isShown() { return shown; }
  }
  Scratch.extensions.register(new AetherScreen());
})(Scratch);
