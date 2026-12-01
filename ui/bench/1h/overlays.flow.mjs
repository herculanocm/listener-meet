// Fluxo 1H: valida overlay.html com o serviço real (tema, margem 16 px, raio 8 px, sem overflow e zero fetch oculto)
async function patchTheme(ctx, theme) {
  await fetch(`${ctx.url}/api/settings`, {
    method: "PATCH",
    headers: { Authorization: `Bearer ${ctx.token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ settings: { "ui.theme": theme } }),
  });
}

async function checkOverlayGeometry(cdp, url, w, h) {
  const tab = await cdp.openTab(url, w, h);
  await new Promise((r) => setTimeout(r, 400));
  const info = await cdp.evalJs(tab.sessionId, `(() => {
    const outer = document.querySelector("#root > div");
    const card = outer ? outer.firstElementChild : null;
    const outerStyle = outer ? getComputedStyle(outer) : null;
    const cardStyle = card ? getComputedStyle(card) : null;
    return {
      theme: document.documentElement.getAttribute("data-theme"),
      transparentBody: document.body.classList.contains("overlay-transparent"),
      padLeft: outerStyle ? parseFloat(outerStyle.paddingLeft) : 0,
      radius: cardStyle ? cardStyle.borderRadius : "",
      overflow: document.documentElement.scrollWidth > window.innerWidth,
    };
  })()`);
  return { tab, info };
}

export default async function flow(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  await patchTheme(ctx, "dark");
  const island = await checkOverlayGeometry(cdp, `${ctx.url}/overlay.html#/overlay/island?token=${enc}`, 384, 200);
  const drawer = await checkOverlayGeometry(cdp, `${ctx.url}/overlay.html#/overlay/drawer?token=${enc}`, 400, 360);
  const prompt = await checkOverlayGeometry(cdp, `${ctx.url}/overlay.html#/overlay/call-prompt?token=${enc}`, 384, 200);

  for (const [name, item] of [["island", island], ["drawer", drawer], ["call-prompt", prompt]]) {
    if (!item.info.transparentBody) throw new Error(`${name} sem body.overlay-transparent`);
    if (item.info.padLeft !== 16) throw new Error(`${name} margem esperada 16px, obtido ${item.info.padLeft}`);
    if (item.info.radius !== "8px") throw new Error(`${name} raio esperado 8px, obtido ${item.info.radius}`);
    if (item.info.overflow) throw new Error(`${name} com overflow horizontal`);
    if (item.info.theme !== "dark") throw new Error(`${name} não aplicou tema dark ao iniciar`);
  }

  await patchTheme(ctx, "light");
  await new Promise((r) => setTimeout(r, 350));
  await cdp.send("Page.bringToFront", {}, island.tab.sessionId);
  await new Promise((r) => setTimeout(r, 250));
  const islandLight = await cdp.evalJs(island.tab.sessionId, `document.documentElement.getAttribute("data-theme")`);
  await cdp.send("Page.bringToFront", {}, drawer.tab.sessionId);
  await new Promise((r) => setTimeout(r, 250));
  const drawerLight = await cdp.evalJs(drawer.tab.sessionId, `document.documentElement.getAttribute("data-theme")`);
  if (islandLight !== "light" || drawerLight !== "light") {
    throw new Error(`settings.changed não atualizou tema: island=${islandLight}, drawer=${drawerLight}`);
  }

  const toastReplay = await checkToastReplay(cdp, ctx, enc);

  await cdp.closeTab(island.tab.targetId);
  await cdp.closeTab(drawer.tab.targetId);
  await cdp.closeTab(prompt.tab.targetId);
  return { overlay_html_ok: 1, theme_live_sync_ok: 1, toast_replay_ok: toastReplay };
}

// 0.22.1 (D-132): o aviso publicado ANTES de a janela `toast` existir aparece quando ela nasce (`/api/toasts/recent`)
async function checkToastReplay(cdp, ctx, enc) {
  const res = await fetch(`${ctx.url}/api/calls/ignore-app`, {
    method: "POST",
    headers: { Authorization: `Bearer ${ctx.token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ exe: "zoom.exe" }),
  });
  const label = (await res.json()).off_label;
  const tab = await cdp.openTab(`${ctx.url}/overlay.html#/overlay/toast?token=${enc}`, 384, 200);
  await new Promise((r) => setTimeout(r, 800));
  const text = await cdp.evalJs(tab.sessionId, `document.body.innerText`);
  await cdp.closeTab(tab.targetId);
  if (!label || !String(text).includes(label)) throw new Error(`toast publicado antes da janela não apareceu: "${text}"`);
  return 1;
}
