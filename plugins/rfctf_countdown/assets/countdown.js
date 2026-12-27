// Shows the time left in <h3 id="gameend">, which the theme header setting
// normally provides, or in a line of its own above the page.
(() => {
  const start = Number(window.init.start) || 0;
  const end = Number(window.init.end) || 0;
  const running = () => Date.now() / 1000 >= start && Date.now() / 1000 < end;
  if (!running()) return;

  let line = document.getElementById("gameend");
  if (!line) {
    line = document.createElement("h3");
    line.id = "gameend";
    line.style.cssText = "margin-top: 70px; margin-bottom: 0; text-align: center";
    document.querySelector("main").before(line);
  }

  const until = seconds => {
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor((seconds % 86400) / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    return `${days}d ${hours}h ${minutes}m ${Math.floor(seconds % 60)}s`;
  };

  const tick = () => {
    if (running()) {
      line.textContent = `Game ends in ${until(end - Date.now() / 1000)}`;
    } else {
      line.textContent = "CTF has ENDED";
      clearInterval(timer);
    }
  };
  const timer = setInterval(tick, 1000);
  tick();
})();
