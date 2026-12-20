// app.js - Shared UI, navigation, forms, parallax, and image cropper logic

function toggleMobileMenu(hamburger, mobileNavOverlay, isActive) {
    if (!hamburger || !mobileNavOverlay) return;

    const shouldBeActive = isActive !== undefined ? isActive : !hamburger.classList.contains('active');
    hamburger.classList.toggle('active', shouldBeActive);
    mobileNavOverlay.classList.toggle('active', shouldBeActive);
    document.body.classList.toggle('no-scroll', shouldBeActive);
    hamburger.setAttribute('aria-expanded', String(shouldBeActive));
}

function closeMobileMenu(hamburger, mobileNavOverlay) {
    toggleMobileMenu(hamburger, mobileNavOverlay, false);
    hamburger?.focus();
}

function setupSubmitAnimation(form) {
    if (!form) return;
    const submitButton = form.querySelector('button[type="submit"], input[type="submit"]');
    if (!submitButton) return;

    const originalLabel = submitButton.tagName === 'BUTTON' ? submitButton.innerHTML : submitButton.value;

    const resetButton = () => {
        submitButton.disabled = false;
        submitButton.classList.remove('loading');
        if (submitButton.tagName === 'BUTTON') {
            submitButton.innerHTML = originalLabel;
        } else {
            submitButton.value = originalLabel;
        }
    };

    form.addEventListener('submit', () => {
        if (!form.checkValidity()) return;
        submitButton.disabled = true;
        submitButton.classList.add('loading');
        if (submitButton.tagName === 'BUTTON') {
            submitButton.innerHTML = '';
        }
    });

    window.addEventListener('pageshow', (event) => {
        if (event.persisted) resetButton();
    });
}

function initMenu() {
    const hamburger = document.querySelector('.hamburger');
    const mobileNavOverlay = document.querySelector('#mobile-nav-overlay');
    const appHeader = document.getElementById('app-header');

    if (!hamburger || !mobileNavOverlay) return;

    const menuLinks = Array.from(mobileNavOverlay.querySelectorAll('a'));
    let currentIndex = -1;

    hamburger.addEventListener('click', () => {
        const wasActive = hamburger.classList.contains('active');
        toggleMobileMenu(hamburger, mobileNavOverlay);

        if (!wasActive) {
            currentIndex = 0;
            menuLinks[currentIndex]?.focus();
        } else {
            hamburger.focus();
        }
    });

    mobileNavOverlay.addEventListener('click', (e) => {
        if (e.target.closest('a') || e.target === mobileNavOverlay) {
            closeMobileMenu(hamburger, mobileNavOverlay);
        }
    });

    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && mobileNavOverlay.classList.contains('active')) {
            closeMobileMenu(hamburger, mobileNavOverlay);
            return;
        }

        if (!mobileNavOverlay.classList.contains('active') || menuLinks.length === 0) return;

        if (e.key === 'ArrowDown') {
            e.preventDefault();
            currentIndex = (currentIndex + 1) % menuLinks.length;
            menuLinks[currentIndex].focus();
        } else if (e.key === 'ArrowUp') {
            e.preventDefault();
            currentIndex = (currentIndex - 1 + menuLinks.length) % menuLinks.length;
            menuLinks[currentIndex].focus();
        }
    });

    if (appHeader) {
        let headerHeight = appHeader.offsetHeight;
        let isHamburgerFixed = false;

        const toggleFixedHamburger = () => {
            const scrolledDown = window.scrollY > headerHeight;
            if (scrolledDown && !isHamburgerFixed) {
                hamburger.classList.add('fixed-on-scroll');
                isHamburgerFixed = true;
            } else if (!scrolledDown && isHamburgerFixed) {
                hamburger.classList.remove('fixed-on-scroll');
                isHamburgerFixed = false;
            }
        };

        toggleFixedHamburger();
        window.addEventListener('scroll', toggleFixedHamburger, { passive: true });
        window.addEventListener('resize', () => {
            headerHeight = appHeader.offsetHeight;
            toggleFixedHamburger();
        });
    }
}

function initForms() {
    const formsToAnimate = [
        document.querySelector('form[action$="/links/create"]'),
        document.querySelector('form[action$="/tasks/new"]'),
        document.querySelector('#downloader-fetch-form'),
    ].filter(Boolean);

    formsToAnimate.forEach(setupSubmitAnimation);
}

function initSmoothScroll() {
    document.addEventListener('click', (e) => {
        const anchor = e.target.closest('nav a, #mobile-nav-overlay a');
        const href = anchor?.getAttribute('href');
        if (href && href.length > 1 && href.startsWith('#')) {
            const target = document.querySelector(href);
            if (target) {
                e.preventDefault();
                target.scrollIntoView({ behavior: 'smooth' });
            }
        }
    });
}

function initParallax() {
    const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (prefersReducedMotion) return;

    const layers = Array.from(document.querySelectorAll('.parallax-layer'));
    const cards = Array.from(document.querySelectorAll('[data-parallax-card]'));

    if (layers.length > 0) {
        let mouseX = 0;
        let mouseY = 0;
        let scrollY = window.scrollY || 0;
        let rafPending = false;

        const renderLayers = () => {
            rafPending = false;
            layers.forEach((layer) => {
                const speed = parseFloat(layer.dataset.parallaxSpeed || '0.1');
                const depth = parseFloat(layer.dataset.parallaxDepth || '12');
                const translateY = -(scrollY * speed) + mouseY * depth;
                const translateX = mouseX * depth;
                layer.style.transform = `translate3d(${translateX.toFixed(1)}px, ${translateY.toFixed(1)}px, 0)`;
            });
        };

        const scheduleRender = () => {
            if (!rafPending) {
                rafPending = true;
                window.requestAnimationFrame(renderLayers);
            }
        };

        window.addEventListener('scroll', () => {
            scrollY = window.scrollY || 0;
            scheduleRender();
        }, { passive: true });

        window.addEventListener('pointermove', (e) => {
            if (e.pointerType !== 'mouse') return;
            mouseX = (e.clientX / window.innerWidth - 0.5) * 2;
            mouseY = (e.clientY / window.innerHeight - 0.5) * 2;
            scheduleRender();
        }, { passive: true });

        renderLayers();
    }

    cards.forEach((card) => {
        const media = card.querySelector('.parallax-hero-media');
        const isTiltCard = card.classList.contains('module-card-tilt');

        card.addEventListener('pointermove', (e) => {
            if (e.pointerType !== 'mouse') return;
            const rect = card.getBoundingClientRect();
            const relX = (e.clientX - rect.left) / rect.width - 0.5;
            const relY = (e.clientY - rect.top) / rect.height - 0.5;

            if (media) {
                media.style.transform = `scale(1.06) translate3d(${(-relX * 18).toFixed(1)}px, ${(-relY * 14).toFixed(1)}px, 0)`;
            }
            if (isTiltCard) {
                const rotY = (relX * 5).toFixed(2);
                const rotX = (-relY * 5).toFixed(2);
                card.style.transform = `perspective(700px) rotateX(${rotX}deg) rotateY(${rotY}deg) translateY(-3px)`;
            }
        });

        card.addEventListener('pointerleave', () => {
            if (media) {
                media.style.transform = '';
            }
            if (isTiltCard) {
                card.style.transform = '';
            }
        });
    });
}

function parseAspectRatio(value) {
    if (!value || value === 'NaN') return NaN;
    if (value.includes('/')) {
        const [num, den] = value.split('/').map(Number);
        return den ? num / den : 1;
    }
    const parsed = parseFloat(value);
    return Number.isFinite(parsed) ? parsed : 1;
}

function initCropper() {
    const Cropper = window.Cropper;
    const imageUploadInput = document.getElementById('image-upload-input');
    const imageToCrop = document.getElementById('image-to-crop');
    const croppedDataInput = document.getElementById('cropped-image-data-uri');
    const cropModal = document.getElementById('crop-modal');
    const saveCropButton = document.querySelector('#crop-modal button[data-action="save"]');
    const cancelCropButton = document.querySelector('#crop-modal button[data-action="cancel"]');
    const aspectRatioSelect = document.getElementById('aspect-ratio-select');
    const cropperControls = document.querySelector('.cropper-controls');

    if (!imageUploadInput || typeof Cropper === 'undefined') return;

    let cropperInstance = null;

    const destroyCropper = () => {
        if (cropperInstance) {
            cropperInstance.destroy();
            cropperInstance = null;
        }
    };

    const hideModal = () => {
        cropModal?.classList.remove('active');
        destroyCropper();
    };

    imageUploadInput.addEventListener('change', (e) => {
        const file = e.target.files?.[0];
        if (!file) return;

        const reader = new FileReader();
        reader.onload = (ev) => {
            if (!imageToCrop || !cropModal || !cropperControls) return;
            imageToCrop.src = ev.target?.result;
            cropModal.classList.add('active');
            cropperControls.style.display = 'flex';

            destroyCropper();
            try {
                const initialRatio = parseAspectRatio(aspectRatioSelect?.value || '1');
                cropperInstance = new Cropper(imageToCrop, {
                    aspectRatio: initialRatio,
                    viewMode: 1,
                    responsive: true,
                    minCropBoxWidth: 100,
                });
            } catch (error) {
                console.error('Error initializing Cropper:', error);
                hideModal();
            }
        };
        reader.onerror = (err) => {
            console.error('FileReader error:', err);
        };
        reader.readAsDataURL(file);
    });

    aspectRatioSelect?.addEventListener('change', () => {
        if (!cropperInstance) return;
        cropperInstance.setAspectRatio(parseAspectRatio(aspectRatioSelect.value));
    });

    saveCropButton?.addEventListener('click', () => {
        if (!cropperInstance || !croppedDataInput) return;
        try {
            const canvas = cropperInstance.getCroppedCanvas({ width: 300, height: 300 });
            croppedDataInput.value = canvas.toDataURL('image/jpeg', 0.85);
            hideModal();
        } catch (error) {
            console.error('Error getting cropped canvas:', error);
            hideModal();
        }
    });

    cancelCropButton?.addEventListener('click', () => {
        hideModal();
        imageUploadInput.value = '';
    });
}

function initLoadingOverlay() {
    const loadingOverlay = document.querySelector('#loading-overlay');
    if (!loadingOverlay) return;
    loadingOverlay.classList.add('fade-out');
    setTimeout(() => {
        loadingOverlay.classList.add('hidden');
    }, 180);
}

document.addEventListener('DOMContentLoaded', () => {
    initLoadingOverlay();
    initMenu();
    initSmoothScroll();
    initParallax();
    initForms();
    initCropper();
});