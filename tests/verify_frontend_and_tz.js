// Automated verification runnable with Node.js (verifies frontend syntax + IANA DST math)
var assert = require("assert");
var fs = require("fs");
var path = require("path");
var vm = require("vm");

// 1. Syntax-check frontend/public/app.js
var appJsPath = path.join(__dirname, "..", "frontend", "public", "app.js");
var src = fs.readFileSync(appJsPath, "utf8");
new vm.Script(src, { filename: "app.js" });
console.log("[PASS] frontend/public/app.js syntax valid");

// 2. Verify IANA America/New_York <-> Africa/Lagos conversion across DST transitions
function getTzParts(date, timeZone) {
  var dtf = new Intl.DateTimeFormat("en-US", {
    timeZone: timeZone,
    hour12: false,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit"
  });
  var parts = dtf.formatToParts(date);
  var map = {};
  for (var i = 0; i < parts.length; i++) map[parts[i].type] = parts[i].value;
  return map;
}

function nyLocalToUtcDate(year, month, day, hour, minute) {
  var approx = new Date(Date.UTC(year, month - 1, day, hour + 5, minute, 0));
  var p = getTzParts(approx, "America/New_York");
  var nyAsUtc = Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day), Number(p.hour) % 24, Number(p.minute), Number(p.second));
  return new Date(Date.UTC(year, month - 1, day, hour, minute, 0) + (approx.getTime() - nyAsUtc));
}

function watHHMM(d) {
  var p = getTzParts(d, "Africa/Lagos");
  return p.hour + ":" + p.minute;
}

// EST winter (UTC-5 -> WAT UTC+1 => +6h)
assert.strictEqual(watHHMM(nyLocalToUtcDate(2027, 1, 14, 9, 30)), "15:30");
assert.strictEqual(watHHMM(nyLocalToUtcDate(2027, 1, 14, 16, 0)), "22:00");
console.log("[PASS] Winter EST -> WAT conversion (09:30 NY = 15:30 WAT, 16:00 NY = 22:00 WAT)");

// EDT summer (UTC-4 -> WAT UTC+1 => +5h)
assert.strictEqual(watHHMM(nyLocalToUtcDate(2027, 7, 15, 9, 30)), "14:30");
assert.strictEqual(watHHMM(nyLocalToUtcDate(2027, 7, 15, 16, 0)), "21:00");
console.log("[PASS] Summer EDT -> WAT conversion (09:30 NY = 14:30 WAT, 16:00 NY = 21:00 WAT)");

// DST transitions 2027
assert.strictEqual(watHHMM(nyLocalToUtcDate(2027, 3, 12, 9, 30)), "15:30");
assert.strictEqual(watHHMM(nyLocalToUtcDate(2027, 3, 15, 9, 30)), "14:30");
assert.strictEqual(watHHMM(nyLocalToUtcDate(2027, 11, 5, 9, 30)), "14:30");
assert.strictEqual(watHHMM(nyLocalToUtcDate(2027, 11, 8, 9, 30)), "15:30");
console.log("[PASS] 2027 Spring-Forward & Fall-Back DST transitions verified");
