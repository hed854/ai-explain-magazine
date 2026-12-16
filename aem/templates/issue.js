(() => {
  "use strict";

  const viewport = document.getElementById("viewport");
  const book = document.getElementById("book");
  if (!viewport || !book) {
    return;
  }

  const doc = document;
  const magazine = book.dataset.magazine || "";
  const issue = book.dataset.issue || "";
  const desktop = window.matchMedia("(min-width: 900px)");
  const reducedMotion = window.matchMedia(
    "(prefers-reduced-motion: reduce)"
  ).matches;

  const sourceMap = new Map();
  doc.querySelectorAll(".article-source").forEach((element) => {
    const article = Number(element.dataset.article);
    if (article) {
      sourceMap.set(article, element);
    }
  });

  const staticPages = Array.from(book.querySelectorAll(":scope > .page"));
  const state = {
    pages: [],
    spreads: [],
    current: 0,
    diagramSeq: 0,
    animTimer: null,
    resizeTimer: null,
  };

  function createElement(tag, className, text) {
    const element = doc.createElement(tag);
    if (className) {
      element.className = className;
    }
    if (text !== undefined) {
      element.textContent = text;
    }
    return element;
  }

  function uniquifySvgIds(root, suffix) {
    const svgs =
      root.tagName.toLowerCase() === "svg"
        ? [root]
        : Array.from(root.querySelectorAll("svg"));
    svgs.forEach((svg, svgIndex) => {
      const mapping = new Map();
      const used = new Set();
      const prefix = `${suffix}-${svgIndex + 1}-`;
      [svg, ...Array.from(svg.querySelectorAll("[id]"))].forEach((element) => {
        if (!element.id) {
          return;
        }
        let nextId = `${prefix}${element.id}`;
        let counter = 2;
        while (used.has(nextId)) {
          nextId = `${prefix}${counter}-${element.id}`;
          counter += 1;
        }
        used.add(nextId);
        if (!mapping.has(element.id)) {
          mapping.set(element.id, nextId);
        }
        element.id = nextId;
      });
      if (!mapping.size) {
        return;
      }
      const rewriteUrls = (value) =>
        value.replace(/url\(#([^)]+)\)/g, (match, id) => {
          const mapped = mapping.get(id);
          return mapped ? `url(#${mapped})` : match;
        });
      [svg, ...Array.from(svg.querySelectorAll("*"))].forEach((element) => {
        Array.from(element.attributes).forEach((attribute) => {
          if (attribute.name === "id") {
            return;
          }
          const value = attribute.value;
          let next = rewriteUrls(value);
          if (
            (attribute.name === "href" ||
              attribute.name === "xlink:href") &&
            value.startsWith("#")
          ) {
            const mapped = mapping.get(value.slice(1));
            if (mapped) {
              next = `#${mapped}`;
            }
          }
          if (next !== value) {
            element.setAttribute(attribute.name, next);
          }
        });
      });
      svg.querySelectorAll("style").forEach((style) => {
        if (!style.textContent) {
          return;
        }
        style.textContent = style.textContent.replace(
          /#([A-Za-z_][\w:-]*)/g,
          (match, id) => {
            const mapped = mapping.get(id);
            return mapped ? `#${mapped}` : match;
          }
        );
      });
    });
  }

  function createBodyPage(article, pageInArticle) {
    const section = createElement("section", "page page-body");
    section.dataset.pageType = "body";
    section.dataset.article = String(article);
    section.dataset.pageInArticle = String(pageInArticle);

    const head = createElement("div", "running-head");
    const issueLabel = book.dataset.issueLabel || "Issue";
    head.appendChild(createElement("span", "", magazine));
    head.appendChild(createElement("span", "", `${issueLabel} ${issue}`));

    const content = createElement("div", "page-content");
    const number = createElement("div", "page-number");
    section.appendChild(head);
    section.appendChild(content);
    section.appendChild(number);
    return section;
  }

  function createMeasurePage() {
    const measure = createElement("section", "page page-body measure-page");
    const content = createElement("div", "page-content");
    measure.appendChild(content);
    doc.body.appendChild(measure);
    return { element: measure, content };
  }

  function fits(content) {
    return content.scrollHeight <= content.clientHeight + 1;
  }

  function appendBoth(target, measure, block) {
    target.appendChild(block);
    measure.appendChild(block.cloneNode(true));
  }

  function splitTextBlock(block, measureContent) {
    const words = (block.textContent || "").trim().split(/\s+/).filter(Boolean);
    if (words.length < 2) {
      return [block, null];
    }
    let best = 1;
    let low = 1;
    let high = words.length;
    while (low <= high) {
      const mid = Math.floor((low + high) / 2);
      const probe = block.cloneNode(false);
      probe.textContent = words.slice(0, mid).join(" ");
      measureContent.innerHTML = "";
      measureContent.appendChild(probe);
      if (fits(measureContent)) {
        best = mid;
        low = mid + 1;
      } else {
        high = mid - 1;
      }
    }
    measureContent.innerHTML = "";
    if (best >= words.length) {
      return [block, null];
    }
    const first = block.cloneNode(false);
    first.textContent = words.slice(0, best).join(" ");
    const rest = block.cloneNode(false);
    rest.textContent = words.slice(best).join(" ");
    return [first, rest];
  }

  function splitPreBlock(block, measureContent) {
    const code = block.querySelector("code");
    if (code && code.querySelector("*")) {
      // Highlighted code is kept intact so Pygments spans survive pagination.
      block.classList.add("code-scroll");
      return [block, null];
    }
    const source = code || block;
    const lines = (source.textContent || "").split("\n");
    if (lines.length < 2) {
      return [block, null];
    }
    let best = 1;
    let low = 1;
    let high = lines.length;
    while (low <= high) {
      const mid = Math.floor((low + high) / 2);
      const probe = block.cloneNode(false);
      const probeCode = doc.createElement(code ? code.tagName : "code");
      probeCode.textContent = lines.slice(0, mid).join("\n");
      probe.appendChild(probeCode);
      measureContent.innerHTML = "";
      measureContent.appendChild(probe);
      if (fits(measureContent)) {
        best = mid;
        low = mid + 1;
      } else {
        high = mid - 1;
      }
    }
    measureContent.innerHTML = "";
    if (best >= lines.length) {
      return [block, null];
    }
    const first = block.cloneNode(false);
    const firstCode = doc.createElement(code ? code.tagName : "code");
    firstCode.textContent = lines.slice(0, best).join("\n");
    first.appendChild(firstCode);
    const rest = block.cloneNode(false);
    rest.classList.add("code-continued");
    const restCode = doc.createElement(code ? code.tagName : "code");
    restCode.textContent = lines.slice(best).join("\n");
    rest.appendChild(restCode);
    return [first, rest];
  }

  function splitListBlock(block, measureContent) {
    const items = Array.from(block.children).filter(
      (child) => child.tagName === "LI"
    );
    if (items.length < 2) {
      return [block, null];
    }
    let best = 1;
    for (let count = 1; count <= items.length; count += 1) {
      const probe = block.cloneNode(false);
      items.slice(0, count).forEach((item) => {
        probe.appendChild(item.cloneNode(true));
      });
      measureContent.innerHTML = "";
      measureContent.appendChild(probe);
      if (fits(measureContent)) {
        best = count;
      } else {
        break;
      }
    }
    measureContent.innerHTML = "";
    if (best >= items.length) {
      return [block, null];
    }
    const first = block.cloneNode(false);
    items.slice(0, best).forEach((item) => {
      first.appendChild(item.cloneNode(true));
    });
    const rest = block.cloneNode(false);
    items.slice(best).forEach((item) => {
      rest.appendChild(item.cloneNode(true));
    });
    if (block.tagName === "OL") {
      const start = Number(block.getAttribute("start") || "1");
      rest.setAttribute("start", String(start + best));
    }
    return [first, rest];
  }

  function cloneTableShell(table) {
    const clone = table.cloneNode(false);
    Array.from(table.children).forEach((child) => {
      if (child.tagName === "THEAD" || child.tagName === "COLGROUP") {
        clone.appendChild(child.cloneNode(true));
      }
    });
    return clone;
  }

  function tableRows(table) {
    const body = table.querySelector("tbody");
    if (body) {
      return Array.from(body.children).filter(
        (child) => child.tagName === "TR"
      );
    }
    return Array.from(table.children).filter(
      (child) => child.tagName === "TR"
    );
  }

  function splitTableBlock(block, measureContent) {
    const rows = tableRows(block);
    if (rows.length < 2) {
      return [block, null];
    }
    let best = 1;
    for (let count = 1; count <= rows.length; count += 1) {
      const probe = cloneTableShell(block);
      const body = doc.createElement("tbody");
      rows.slice(0, count).forEach((row) => {
        body.appendChild(row.cloneNode(true));
      });
      probe.appendChild(body);
      measureContent.innerHTML = "";
      measureContent.appendChild(probe);
      if (fits(measureContent)) {
        best = count;
      } else {
        break;
      }
    }
    measureContent.innerHTML = "";
    if (best >= rows.length) {
      return [block, null];
    }
    const first = cloneTableShell(block);
    const firstBody = doc.createElement("tbody");
    rows.slice(0, best).forEach((row) => {
      firstBody.appendChild(row.cloneNode(true));
    });
    first.appendChild(firstBody);
    const rest = cloneTableShell(block);
    const restBody = doc.createElement("tbody");
    rows.slice(best).forEach((row) => {
      restBody.appendChild(row.cloneNode(true));
    });
    rest.appendChild(restBody);
    return [first, rest];
  }

  function splitBlock(block, measureContent) {
    const tag = block.tagName;
    if (tag === "PRE") {
      return splitPreBlock(block, measureContent);
    }
    if (tag === "UL" || tag === "OL") {
      return splitListBlock(block, measureContent);
    }
    if (tag === "TABLE") {
      return splitTableBlock(block, measureContent);
    }
    if (block.classList.contains("diagram-block")) {
      // Diagrams are scaled as a whole; never split them across pages.
      return [block, null];
    }
    if (block.classList.contains("math-block")) {
      block.classList.add("math-scroll");
      return [block, null];
    }
    if (tag === "P" || tag === "BLOCKQUOTE" || tag === "DIV") {
      return splitTextBlock(block, measureContent);
    }
    return [block, null];
  }

  function paginate(source) {
    const article = Number(source.dataset.article);
    const measure = createMeasurePage();
    const result = [];
    let page = createBodyPage(article, 1);
    let content = page.querySelector(".page-content");
    result.push(page);

    let blocks = Array.from(source.children).filter(
      (child) => child.nodeType === 1
    );
    let cursor = 0;
    let guard = 0;

    while (cursor < blocks.length && guard < 6000) {
      guard += 1;
      const block = blocks[cursor].cloneNode(true);
      if (block.classList.contains("diagram-block")) {
        state.diagramSeq += 1;
        uniquifySvgIds(block, `page-${state.diagramSeq}`);
      }
      appendBoth(content, measure.content, block);

      if (fits(measure.content)) {
        cursor += 1;
        continue;
      }

      content.removeChild(content.lastElementChild);
      measure.content.removeChild(measure.content.lastElementChild);

      if (content.children.length === 0) {
        const [first, rest] = splitBlock(block, measure.content);
        if (first) {
          appendBoth(content, measure.content, first);
        }
        if (rest) {
          const next = createBodyPage(article, result.length + 1);
          result.push(next);
          page = next;
          content = next.querySelector(".page-content");
          measure.content.innerHTML = "";
          blocks.splice(cursor + 1, 0, rest);
          cursor += 1;
        } else if (!first) {
          appendBoth(content, measure.content, block);
          cursor += 1;
        } else {
          cursor += 1;
        }
      } else {
        const next = createBodyPage(article, result.length + 1);
        result.push(next);
        page = next;
        content = next.querySelector(".page-content");
        measure.content.innerHTML = "";
      }
    }

    while (
      result.length > 1 &&
      !result[result.length - 1].querySelector(".page-content")
        .children.length
    ) {
      result.pop();
    }

    for (let index = 0; index < result.length - 1; index += 1) {
      const currentContent = result[index].querySelector(".page-content");
      const last = currentContent.lastElementChild;
      if (last && /^H[1-6]$/.test(last.tagName)) {
        currentContent.removeChild(last);
        const nextContent = result[index + 1].querySelector(".page-content");
        nextContent.insertBefore(last, nextContent.firstChild);
      }
    }

    for (let index = result.length - 1; index > 0; index -= 1) {
      if (!result[index].querySelector(".page-content").children.length) {
        result.splice(index, 1);
      }
    }

    measure.element.remove();
    return result;
  }

  function buildSpreads(pages) {
    const spreads = [];
    if (!pages.length) {
      return spreads;
    }
    if (!desktop.matches) {
      pages.forEach((page) => spreads.push([page]));
      return spreads;
    }
    spreads.push([pages[0]]);
    let index = 1;
    while (index < pages.length) {
      spreads.push([pages[index], pages[index + 1] || null]);
      index += 2;
    }
    return spreads;
  }

  function createSpread(pages) {
    const spread = createElement("div", "spread");
    if (
      pages.length === 1 &&
      pages[0] &&
      pages[0].dataset.pageType === "cover"
    ) {
      spread.dataset.kind = "cover";
    }
    pages.forEach((page) => {
      const slot = createElement("div", "page-slot");
      if (page) {
        slot.appendChild(page);
      } else {
        slot.appendChild(createElement("div", "page page-blank"));
      }
      spread.appendChild(slot);
    });
    return spread;
  }

  function updateToc() {
    state.pages.forEach((page, index) => {
      if (page.dataset.pageType !== "opener") {
        return;
      }
      const article = page.dataset.article;
      doc.querySelectorAll(`[data-toc-page="${article}"]`).forEach((node) => {
        node.textContent = String(index + 1);
      });
    });
  }

  function updateControls() {
    const atStart = state.current <= 0;
    const atEnd = state.current >= state.spreads.length - 1;
    doc.querySelectorAll('[data-action="prev"]').forEach((button) => {
      button.disabled = atStart;
    });
    doc.querySelectorAll('[data-action="next"]').forEach((button) => {
      button.disabled = atEnd;
    });
    const spread = state.spreads[state.current] || [];
    const indices = spread
      .filter((page) => page)
      .map((page) => state.pages.indexOf(page))
      .filter((index) => index >= 0);
    const first = indices.length ? Math.min(...indices) + 1 : 1;
    const last = indices.length ? Math.max(...indices) + 1 : 1;
    const counter = doc.querySelector("[data-page-counter]");
    if (counter) {
      counter.textContent =
        first === last
          ? `${first} / ${state.pages.length}`
          : `${first}\u2013${last} / ${state.pages.length}`;
    }
    const progress = doc.querySelector("[data-progress]");
    if (progress && state.pages.length) {
      progress.style.width = `${(last / state.pages.length) * 100}%`;
    }
  }

  function setHash(article) {
    try {
      history.replaceState(null, "", `#article-${article}`);
    } catch (error) {
      /* file:// and some browsers do not allow replaceState */
    }
  }

  function goToSpread(index, direction, initial) {
    if (!state.spreads.length) {
      return;
    }
    const target = Math.max(
      0,
      Math.min(index, state.spreads.length - 1)
    );
    if (!initial && target === state.current) {
      return;
    }

    let olds = Array.from(viewport.querySelectorAll(".spread"));
    if (state.animTimer) {
      window.clearTimeout(state.animTimer);
      state.animTimer = null;
      olds.forEach((old) => old.remove());
      olds = [];
    }

    const spread = createSpread(state.spreads[target]);
    viewport.appendChild(spread);

    if (!initial && !reducedMotion && direction && olds.length) {
      olds.forEach((old) => {
        old.classList.add(
          direction > 0 ? "leaving-next" : "leaving-prev"
        );
      });
      spread.classList.add(
        direction > 0 ? "entering-next" : "entering-prev"
      );
      state.animTimer = window.setTimeout(() => {
        olds.forEach((old) => old.remove());
        state.animTimer = null;
      }, 480);
    } else {
      olds.forEach((old) => old.remove());
    }

    state.current = target;
    updateControls();
  }

  function goToArticle(article, initial) {
    const index = state.spreads.findIndex((spread) =>
      spread.some(
        (page) =>
          page &&
          page.dataset.pageType === "opener" &&
          Number(page.dataset.article) === article
      )
    );
    if (index >= 0) {
      goToSpread(index, index > state.current ? 1 : -1, initial);
      setHash(article);
    }
  }

  function goToContents(initial) {
    const index = state.spreads.findIndex((spread) =>
      spread.some(
        (page) => page && page.dataset.pageType === "toc"
      )
    );
    if (index >= 0) {
      goToSpread(index, index > state.current ? 1 : -1, initial);
    }
  }

  function parseHash() {
    const match = window.location.hash.match(/^#article-(\d+)$/);
    return match ? Number(match[1]) : null;
  }

  async function buildBook() {
    viewport.querySelectorAll(".spread").forEach((spread) => spread.remove());
    book.innerHTML = "";
    staticPages.forEach((page) => book.appendChild(page));
    state.diagramSeq = 0;

    staticPages.forEach((page) => {
      if (page.dataset.pageType !== "opener") {
        return;
      }
      const article = Number(page.dataset.article);
      const source = sourceMap.get(article);
      if (!source) {
        return;
      }
      const bodyPages = paginate(source);
      let reference = page;
      bodyPages.forEach((bodyPage) => {
        reference.after(bodyPage);
        reference = bodyPage;
      });
    });

    state.pages = Array.from(book.querySelectorAll(":scope > .page"));
    state.spreads = buildSpreads(state.pages);
    state.pages.forEach((page, index) => {
      const number = page.querySelector(".page-number");
      if (number) {
        number.textContent = String(index + 1);
      }
    });
    updateToc();
  }

  async function renderDiagrams() {
    const blocks = Array.from(
      doc.querySelectorAll(".article-source .diagram-block")
    );
    const mermaid = window.mermaid;
    if (!blocks.length || !mermaid) {
      return;
    }
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: "strict",
      theme: "base",
      themeVariables: {
        fontFamily: '"Inter", "Helvetica Neue", Arial, sans-serif',
        primaryColor: "#e8eeff",
        primaryBorderColor: "#1f5eff",
        primaryTextColor: "#121418",
        lineColor: "#363b44",
        secondaryColor: "#f3f5fa",
        tertiaryColor: "#ffffff",
      },
      flowchart: { useMaxWidth: true },
      sequence: { useMaxWidth: true },
    });
    let index = 0;
    for (const block of blocks) {
      const sourceElement = block.querySelector(".diagram-source");
      const target = block.querySelector(".diagram-render");
      if (!sourceElement || !target) {
        continue;
      }
      const source = (sourceElement.textContent || "").trim();
      if (!source) {
        continue;
      }
      index += 1;
      const article = block.closest(".article-source");
      const articleNumber = article ? article.dataset.article || "0" : "0";
      try {
        const rendered = await mermaid.render(
          `aem-mermaid-${articleNumber}-${index}`,
          source
        );
        if (rendered && rendered.svg) {
          target.innerHTML = rendered.svg;
          block.classList.add("diagram-rendered");
        }
      } catch (error) {
        block.classList.add("diagram-failed");
        if (window.console && window.console.warn) {
          window.console.warn("AEM Mermaid diagram failed:", error);
        }
      }
    }
  }

  async function waitForImages() {
    const images = Array.from(doc.querySelectorAll(".article-source img"));
    await Promise.all(
      images.map(
        (image) =>
          new Promise((resolve) => {
            if (image.complete) {
              resolve();
              return;
            }
            const done = () => resolve();
            image.addEventListener("load", done, { once: true });
            image.addEventListener("error", done, { once: true });
            window.setTimeout(done, 4000);
          })
      )
    );
  }

  async function rebuild() {
    const currentSpread = state.spreads[state.current] || [];
    const anchor = currentSpread.find((page) => page) || null;
    const article = anchor ? Number(anchor.dataset.article) : 0;
    const pageInArticle = anchor ? anchor.dataset.pageInArticle : null;

    await buildBook();

    let target = 0;
    if (article) {
      target = state.spreads.findIndex((spread) =>
        spread.some(
          (page) =>
            page &&
            Number(page.dataset.article) === article &&
            page.dataset.pageInArticle === pageInArticle
        )
      );
      if (target < 0) {
        target = state.spreads.findIndex((spread) =>
          spread.some(
            (page) =>
              page &&
              Number(page.dataset.article) === article &&
              page.dataset.pageType === "opener"
          )
        );
      }
    }
    goToSpread(target >= 0 ? target : 0, 0, true);
  }

  function buildPrintEdition() {
    let print = doc.querySelector(".print-edition");
    if (!print) {
      print = createElement("div", "print-edition");
      doc.body.appendChild(print);
    }
    print.innerHTML = "";
    if (!state.pages.length) {
      return;
    }

    const a4Width = Math.round((210 / 25.4) * 96);
    const a4Height = Math.round((297 / 25.4) * 96);
    const reference =
      state.pages.find((page) => page.offsetWidth > 0) || state.pages[0];
    const pageWidth = reference.offsetWidth || 619;
    const pageHeight = reference.offsetHeight || 860;
    const scale = Math.min(a4Width / pageWidth, a4Height / pageHeight);
    const offsetX = Math.max(0, (a4Width - pageWidth * scale) / 2);
    const offsetY = Math.max(0, (a4Height - pageHeight * scale) / 2);

    state.pages.forEach((page, index) => {
      const sheet = createElement("div", "print-sheet");
      const clone = page.cloneNode(true);
      uniquifySvgIds(clone, `print-${index + 1}`);
      clone.querySelectorAll("img").forEach((image) => {
        image.loading = "eager";
      });
      clone.style.width = `${pageWidth}px`;
      clone.style.height = `${pageHeight}px`;
      clone.style.position = "absolute";
      clone.style.left = `${offsetX}px`;
      clone.style.top = `${offsetY}px`;
      clone.style.transformOrigin = "top left";
      clone.style.transform = `scale(${scale})`;
      clone.style.boxShadow = "none";
      sheet.appendChild(clone);
      print.appendChild(sheet);
    });
  }

  async function toggleFullscreen() {
    try {
      if (doc.fullscreenElement) {
        await doc.exitFullscreen();
      } else {
        await doc.documentElement.requestFullscreen();
      }
    } catch (error) {
      /* fullscreen is a progressive enhancement */
    }
  }

  doc.addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof Element)) {
      return;
    }
    const tocLink = target.closest("[data-toc-link]");
    if (tocLink) {
      event.preventDefault();
      goToArticle(Number(tocLink.dataset.tocLink), false);
      return;
    }
    const action = target.closest("[data-action]");
    if (!action) {
      return;
    }
    switch (action.dataset.action) {
      case "prev":
        goToSpread(state.current - 1, -1, false);
        break;
      case "next":
        goToSpread(state.current + 1, 1, false);
        break;
      case "contents":
        goToContents(false);
        break;
      case "fullscreen":
        toggleFullscreen();
        break;
      case "pdf":
        buildPrintEdition();
        window.print();
        break;
      default:
        break;
    }
  });

  doc.addEventListener("keydown", (event) => {
    const target = event.target;
    if (
      target instanceof Element &&
      target.closest("input, textarea, select, [contenteditable]")
    ) {
      return;
    }
    switch (event.key) {
      case "ArrowRight":
      case "PageDown":
        event.preventDefault();
        goToSpread(state.current + 1, 1, false);
        break;
      case "ArrowLeft":
      case "PageUp":
        event.preventDefault();
        goToSpread(state.current - 1, -1, false);
        break;
      case "Home":
        event.preventDefault();
        goToSpread(0, -1, false);
        break;
      case "End":
        event.preventDefault();
        goToSpread(state.spreads.length - 1, 1, false);
        break;
      case "f":
      case "F":
        event.preventDefault();
        toggleFullscreen();
        break;
      case "p":
      case "P":
        event.preventDefault();
        buildPrintEdition();
        window.print();
        break;
      default:
        break;
    }
  });

  let touchX = null;
  let touchY = null;
  viewport.addEventListener(
    "touchstart",
    (event) => {
      const touch = event.changedTouches[0];
      touchX = touch.clientX;
      touchY = touch.clientY;
    },
    { passive: true }
  );
  viewport.addEventListener(
    "touchend",
    (event) => {
      if (touchX === null || touchY === null) {
        return;
      }
      const touch = event.changedTouches[0];
      const dx = touch.clientX - touchX;
      const dy = touch.clientY - touchY;
      touchX = null;
      touchY = null;
      if (Math.abs(dx) < 42 || Math.abs(dx) < Math.abs(dy)) {
        return;
      }
      if (dx < 0) {
        goToSpread(state.current + 1, 1, false);
      } else {
        goToSpread(state.current - 1, -1, false);
      }
    },
    { passive: true }
  );

  window.addEventListener("resize", () => {
    if (state.resizeTimer) {
      window.clearTimeout(state.resizeTimer);
    }
    state.resizeTimer = window.setTimeout(() => {
      state.resizeTimer = null;
      rebuild();
    }, 220);
  });

  window.addEventListener("hashchange", () => {
    const article = parseHash();
    if (article) {
      goToArticle(article, false);
    }
  });

  window.addEventListener("beforeprint", buildPrintEdition);

  async function init() {
    try {
      await renderDiagrams();
      await waitForImages();
      if (doc.fonts && doc.fonts.ready) {
        await doc.fonts.ready;
      }
      await buildBook();
      const article = parseHash();
      if (article) {
        goToArticle(article, true);
      } else {
        goToSpread(0, 0, true);
      }
    } catch (error) {
      if (window.console && window.console.error) {
        window.console.error("AEM magazine layout failed:", error);
      }
      const note = doc.querySelector(".nojs-note");
      if (note) {
        note.style.display = "block";
      }
    } finally {
      doc.body.classList.add("ready");
      updateControls();
    }
  }

  init();
})();
