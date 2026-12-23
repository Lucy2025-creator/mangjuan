(() => {
  if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return;
  if (!window.THREE) return;

  const overlay = document.createElement('div');
  overlay.id = 'mj-splash';
  overlay.innerHTML = `
    <div class="splash-webgl" id="splash-webgl"></div>
    <div class="splash-vignette"></div>
    <div class="splash-copy">
      <span class="splash-kicker">MANJUAN / MULTI-SOURCE READER</span>
      <h1>漫卷</h1>
      <p>把散落在各站的故事，收进同一个书架。</p>
      <div class="splash-load"><span id="splash-bar"></span></div>
      <small id="splash-status">正在点亮来源星图…</small>
    </div>
    <button type="button" class="splash-skip" aria-label="跳过启动动画">跳过</button>`;
  document.body.appendChild(overlay);
  document.body.classList.add('mj-splashing');

  const mount = overlay.querySelector('#splash-webgl');
  let renderer, scene, camera, frame = 0, stopped = false, start = performance.now();
  const clock = new THREE.Clock();

  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(window.innerWidth, window.innerHeight);
    renderer.setClearColor(0x000000, 0);
    mount.appendChild(renderer.domElement);

    scene = new THREE.Scene();
    scene.fog = new THREE.FogExp2(0x081012, 0.035);
    camera = new THREE.PerspectiveCamera(46, window.innerWidth / window.innerHeight, 0.1, 200);
    camera.position.set(0, 0, 21);

    const group = new THREE.Group();
    scene.add(group);

    const knot = new THREE.Mesh(
      new THREE.TorusKnotGeometry(3.4, 0.68, 220, 26, 2, 3),
      new THREE.MeshPhysicalMaterial({
        color: 0xadddc6, metalness: 0.35, roughness: 0.16,
        transparent: true, opacity: 0.82, clearcoat: 1, clearcoatRoughness: 0.18,
        emissive: 0x12372c, emissiveIntensity: 0.55,
      })
    );
    group.add(knot);

    const wire = new THREE.Mesh(
      new THREE.IcosahedronGeometry(5.6, 1),
      new THREE.MeshBasicMaterial({ color: 0x7ee7ff, wireframe: true, transparent: true, opacity: 0.16 })
    );
    group.add(wire);

    const ringMaterial = new THREE.MeshBasicMaterial({ color: 0xbbadff, transparent: true, opacity: 0.22, side: THREE.DoubleSide });
    for (let i = 0; i < 3; i++) {
      const ring = new THREE.Mesh(new THREE.RingGeometry(6.1 + i * 1.35, 6.14 + i * 1.35, 128), ringMaterial);
      ring.rotation.x = Math.PI / 2 + i * 0.25;
      ring.rotation.y = i * 0.9;
      group.add(ring);
    }

    const particleCount = 2200;
    const positions = new Float32Array(particleCount * 3);
    const colors = new Float32Array(particleCount * 3);
    const palette = [new THREE.Color(0xadddc6), new THREE.Color(0x8fe7ff), new THREE.Color(0xbbadff), new THREE.Color(0xf4f8f1)];
    for (let i = 0; i < particleCount; i++) {
      const radius = 8 + Math.random() * 34;
      const theta = Math.random() * Math.PI * 2;
      const phi = Math.acos(2 * Math.random() - 1);
      positions[i * 3] = radius * Math.sin(phi) * Math.cos(theta);
      positions[i * 3 + 1] = radius * Math.cos(phi) * 0.55;
      positions[i * 3 + 2] = radius * Math.sin(phi) * Math.sin(theta);
      const color = palette[Math.floor(Math.random() * palette.length)];
      colors[i * 3] = color.r; colors[i * 3 + 1] = color.g; colors[i * 3 + 2] = color.b;
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    geometry.setAttribute('color', new THREE.BufferAttribute(colors, 3));
    const particles = new THREE.Points(geometry, new THREE.PointsMaterial({
      size: 0.19, vertexColors: true, transparent: true, opacity: 0.86,
      blending: THREE.AdditiveBlending, depthWrite: false, sizeAttenuation: true,
    }));
    scene.add(particles);

    const shards = new THREE.Group();
    for (let i = 0; i < 18; i++) {
      const shard = new THREE.Mesh(
        new THREE.TetrahedronGeometry(0.22 + Math.random() * 0.5),
        new THREE.MeshBasicMaterial({ color: i % 3 === 0 ? 0xbbadff : 0xadddc6, transparent: true, opacity: 0.34 })
      );
      shard.position.set((Math.random() - 0.5) * 18, (Math.random() - 0.5) * 12, (Math.random() - 0.5) * 12);
      shard.userData.speed = 0.4 + Math.random();
      shards.add(shard);
    }
    scene.add(shards);

    scene.add(new THREE.AmbientLight(0x8fd9c6, 0.72));
    const light = new THREE.PointLight(0x9de9ff, 2.4, 80);
    light.position.set(6, 7, 10);
    scene.add(light);
    const light2 = new THREE.PointLight(0xbbadff, 1.8, 80);
    light2.position.set(-7, -5, 8);
    scene.add(light2);

    let mouseX = 0, mouseY = 0;
    const onMove = event => {
      mouseX = (event.clientX / window.innerWidth - 0.5) * 0.8;
      mouseY = (event.clientY / window.innerHeight - 0.5) * 0.5;
    };
    window.addEventListener('pointermove', onMove, { passive: true });

    function animate() {
      if (stopped) return;
      requestAnimationFrame(animate);
      const t = clock.getElapsedTime();
      const elapsed = performance.now() - start;
      group.rotation.y = t * 0.35;
      group.rotation.x = Math.sin(t * 0.35) * 0.16;
      knot.rotation.z = t * 0.5;
      wire.rotation.y = -t * 0.18;
      particles.rotation.y = t * 0.045;
      particles.rotation.x = Math.sin(t * 0.1) * 0.1;
      shards.children.forEach((shard, index) => {
        shard.rotation.x += 0.01 * shard.userData.speed;
        shard.rotation.y += 0.008 * shard.userData.speed;
        shard.position.y += Math.sin(t * shard.userData.speed + index) * 0.002;
      });
      camera.position.x += (mouseX * 2.6 - camera.position.x) * 0.035;
      camera.position.y += (-mouseY * 1.8 - camera.position.y) * 0.035;
      camera.lookAt(0, 0, 0);
      const bar = overlay.querySelector('#splash-bar');
      if (bar) bar.style.width = Math.min(100, elapsed / 2600 * 100) + '%';
      renderer.render(scene, camera);
    }
    animate();

    const resize = () => {
      if (!renderer) return;
      camera.aspect = window.innerWidth / window.innerHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(window.innerWidth, window.innerHeight);
    };
    window.addEventListener('resize', resize, { passive: true });
  } catch {
    overlay.classList.add('splash-fallback');
  }

  function status(text) {
    const node = overlay.querySelector('#splash-status');
    if (node) node.textContent = text;
  }
  setTimeout(() => status('正在连接 471+ 个搜索节点…'), 900);
  setTimeout(() => status('正在恢复你的书架与进度…'), 1700);

  function close() {
    if (stopped) return;
    stopped = true;
    overlay.classList.add('splash-out');
    document.body.classList.remove('mj-splashing');
    setTimeout(() => {
      overlay.remove();
      try { renderer?.dispose(); } catch { /* noop */ }
    }, 700);
  }
  overlay.querySelector('.splash-skip').addEventListener('click', close);
  setTimeout(close, 3000);
  window.MjSplash = { close };
})();
