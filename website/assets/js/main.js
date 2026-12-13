// Shared site behavior
(function () {
  // Mark active nav link
  const path = location.pathname.split('/').pop() || 'index.html';
  document.querySelectorAll('.nav-links a').forEach(a => {
    const href = a.getAttribute('href');
    if (href === path || (path === '' && href === 'index.html')) {
      a.classList.add('active');
    }
  });

  // Tab switching
  document.querySelectorAll('[data-tabs]').forEach(root => {
    const tabs = root.querySelectorAll('.tab');
    const panels = root.querySelectorAll('.tab-panel');
    tabs.forEach((tab, i) => {
      tab.addEventListener('click', () => {
        tabs.forEach(t => t.classList.remove('active'));
        panels.forEach(p => p.classList.remove('active'));
        tab.classList.add('active');
        if (panels[i]) panels[i].classList.add('active');
        if (window.anime) {
          anime({ targets: panels[i], opacity: [0, 1], translateY: [12, 0], duration: 400, easing: 'easeOutCubic' });
        }
      });
    });
  });

  // Scroll reveal
  if (window.anime) {
    const io = new IntersectionObserver((entries) => {
      entries.forEach(e => {
        if (e.isIntersecting) {
          anime({ targets: e.target, opacity: [0, 1], translateY: [24, 0], duration: 700, easing: 'easeOutExpo' });
          io.unobserve(e.target);
        }
      });
    }, { threshold: 0.12 });
    document.querySelectorAll('[data-reveal]').forEach(el => {
      el.style.opacity = 0;
      io.observe(el);
    });
  }

  // Hero title stagger
  if (window.anime && document.querySelector('.hero-title')) {
    anime({
      targets: '.hero-title .word',
      opacity: [0, 1],
      translateY: [40, 0],
      delay: anime.stagger(80),
      duration: 900,
      easing: 'easeOutExpo'
    });
  }
})();
