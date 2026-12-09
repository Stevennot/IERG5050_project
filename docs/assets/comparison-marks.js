"use strict";

function appMark(app) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 128;
  canvas.setAttribute("aria-hidden", "true");
  const ctx = canvas.getContext("2d");
  ctx.scale(4, 4);
  ctx.lineCap = ctx.lineJoin = "round";
  const colors = {Phone:"#28855f", Venmo:"#3979b8", Gmail:"#fff", Amazon:"#263143", Spotify:"#16372c", Todoist:"#ce4c3d",
    Splitwise:"#246957", "Simple Note":"#fbf2dd", "File System":"#365a90"};
  ctx.fillStyle = colors[app];
  ctx.fillRect(0, 0, 32, 32);
  function stroke(color, width, points) {
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.beginPath();
    ctx.moveTo(...points[0]);
    points.slice(1).forEach(p => ctx.lineTo(...p));
    ctx.stroke();
  }
  if (app === "Phone") {
    ctx.fillStyle = "#fff";
    ctx.beginPath();
    ctx.ellipse(16, 15, 10.5, 8.5, 0, 0, 2 * Math.PI);
    ctx.fill();
    ctx.beginPath();
    ctx.moveTo(10, 20); ctx.lineTo(8, 26); ctx.lineTo(16, 22); ctx.fill();
    ctx.fillStyle = colors.Phone;
    [11, 16, 21].forEach(x => {ctx.beginPath(); ctx.arc(x, 15, 1.3, 0, 2 * Math.PI); ctx.fill();});
  } else if (app === "Venmo") {
    ctx.fillStyle = "#fff"; ctx.font = "italic 900 25px Segoe UI, sans-serif"; ctx.fillText("V", 6, 25);
  } else if (app === "Amazon") {
    ctx.fillStyle = "#fff"; ctx.font = "bold 27px Georgia"; ctx.fillText("a", 8, 21);
    ctx.strokeStyle = "#ffba54"; ctx.lineWidth = 1.8; ctx.beginPath();
    ctx.moveTo(6, 24); ctx.quadraticCurveTo(16, 30, 26, 23); ctx.stroke();
    stroke("#ffba54", 1.6, [[22,23],[26,22],[25,26]]);
  } else if (app === "Gmail") {
    stroke("#4285f4", 4.4, [[5,10],[5,24]]);
    stroke("#34a853", 4.4, [[27,10],[27,24]]);
    stroke("#ea4335", 4.3, [[5,10],[16,18],[27,10]]);
  } else if (app === "Spotify") {
    ctx.fillStyle = "#66d99b"; ctx.beginPath(); ctx.arc(16, 16, 12, 0, Math.PI*2); ctx.fill();
    for (let i = 0; i < 3; i++) {
      ctx.strokeStyle = "#16372c"; ctx.lineWidth = 1.9 - i * .22; ctx.beginPath();
      ctx.moveTo(8.4 + i, 12 + i * 3.9);
      ctx.quadraticCurveTo(17, 9.5 + i * 3.7, 24 - i, 14 + i * 3.5); ctx.stroke();
    }
  } else if (app === "Todoist") {
    [9,14,19].forEach(y => stroke("#fff", 1.9, [[6,y+3],[11,y+6],[25,y-2]]));
  } else if (app === "Splitwise") {
    stroke("#b3ebcd", 3.2, [[8,9],[23,9],[9,23],[24,23]]);
    stroke("#fff", 1.8, [[20,15],[24,19]]);
  } else if (app === "Simple Note") {
    ctx.fillStyle="#f0c96f"; ctx.fillRect(5,5,22,5);
    [14,19,24].forEach(y=>stroke("#89754b",1.5,[[8,y],[24,y]]));
  } else if (app === "File System") {
    ctx.fillStyle="#c7defa"; ctx.fillRect(5,9,10,5);ctx.fillRect(5,12,22,13);
    stroke("#7299c8",1.4,[[6,15],[26,15]]);
  }
  return canvas;
}
