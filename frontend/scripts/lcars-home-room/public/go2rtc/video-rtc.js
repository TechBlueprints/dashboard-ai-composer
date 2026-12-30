// A stand-in for the camera server's player, for the bench only (measure.mjs): the page asks for
// a player at this address, and this one has a drawn picture that plays. No camera is asked.
const HILLS = [[0, 560], [420, 380], [760, 520], [1280, 420], [1280, 720], [0, 720]];

export class VideoRTC extends HTMLElement {
  /** What the page does to the player once there is one. */
  oninit() {
    this.video = Object.assign(document.createElement("video"), { muted: true, autoplay: true, playsInline: true });
    this.append(this.video);
  }

  set src(address) {
    this.camera = new URL(address).searchParams.get("src");
  }

  connectedCallback() {
    if (this.video) return;
    this.oninit();
    const canvas = Object.assign(document.createElement("canvas"), { width: 1280, height: 720 });
    const pen = canvas.getContext("2d");
    const hue = [...this.camera].reduce((sum, letter) => sum + 7 * letter.charCodeAt(0), 0) % 360;
    const draw = () => {
      pen.fillStyle = `hsl(${hue} 40% 50%)`;
      pen.fillRect(0, 0, 1280, 720);
      pen.fillStyle = `hsl(${hue} 30% 18%)`;
      pen.beginPath();
      HILLS.forEach(([x, y]) => pen.lineTo(x, y));
      pen.fill();
      // A line near its edge shows where a picture is cut
      pen.strokeStyle = "white";
      pen.lineWidth = 6;
      pen.strokeRect(20, 20, 1240, 680);
    };
    draw();
    this.drawing = setInterval(draw, 200);
    this.video.srcObject = canvas.captureStream(5);
    this.video.play().catch(() => {});
  }

  disconnectedCallback() {
    clearInterval(this.drawing);
  }
}
