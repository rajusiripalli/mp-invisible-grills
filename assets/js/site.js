/* site.js - behaviour for the homepage.
   Replaces the template's main.js, which depends on plugins (slick, nice-select,
   ajaxchimp, form-validator) that were loaded from an unrelated third-party site. */
jQuery(function ($) {
  'use strict';

  /* Sticky header */
  var $navbar = $('.navbar-area');
  $(window).on('scroll', function () {
    $navbar.toggleClass('is-sticky', $(this).scrollTop() > 350);
  });

  /* Mobile menu (meanmenu) */
  $('.mean-menu').meanmenu({ meanScreenWidth: '1199', onePage: true });

  /* Hero carousel */
  $('.home-slides').owlCarousel({
    loop: false,      /* no cloned slides, so the page keeps a single <h1> */
    rewind: true,
    nav: false,
    dots: true,
    autoplay: true,
    autoplayTimeout: 5000,
    autoplayHoverPause: true,
    items: 1,
    margin: 5
  });

  /* Accordion (Why choose us) */
  function toggleAccordion($title) {
    var $content = $title.next('.accordion-content');
    var opening = !$title.hasClass('active');
    var $accordion = $title.closest('.accordion');
    $accordion.find('.accordion-title').removeClass('active').attr('aria-expanded', 'false');
    $accordion.find('.accordion-content').slideUp('fast').removeClass('show');
    if (opening) {
      $title.addClass('active').attr('aria-expanded', 'true');
      $content.slideDown('fast').addClass('show');
    }
  }
  $('.accordion .accordion-title').on('click', function () { toggleAccordion($(this)); })
    .on('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggleAccordion($(this)); }
    });

  /* Back to top */
  $(window).on('scroll', function () {
    $('.go-top').toggleClass('active', $(this).scrollTop() > 600);
  });
  $('.go-top').on('click keydown', function (e) {
    if (e.type === 'keydown' && e.key !== 'Enter' && e.key !== ' ') { return; }
    e.preventDefault();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  });

  /* Gallery lightbox */
  var $lightbox = $('<div class="lightbox" role="dialog" aria-modal="true" aria-label="Image preview">' +
    '<button type="button" class="lightbox__close" aria-label="Close preview">&times;</button><img alt=""></div>').appendTo('body');
  function closeLightbox() { $lightbox.removeClass('open'); }
  $('[data-lightbox]').on('click', function (e) {
    e.preventDefault();
    $lightbox.find('img').attr({ src: $(this).attr('href'), alt: $(this).attr('data-alt') || '' });
    $lightbox.addClass('open');
  });
  $lightbox.on('click', function (e) { if (e.target !== $lightbox.find('img')[0]) { closeLightbox(); } });
  $(document).on('keydown', function (e) { if (e.key === 'Escape') { closeLightbox(); } });
  /* Contact form: compose a WhatsApp message (no server needed) */
  $('.wa-form').on('submit', function (e) {
    e.preventDefault();
    var $f = $(this), num = ($f.attr('data-wa') || '').replace(/\D/g, ''), $note = $f.find('.wa-form__note');
    if (!num) {
      $note.text('WhatsApp number is not configured yet. Please use the call button instead.').prop('hidden', false);
      return;
    }
    var area = $.trim($f.find('[name=area]').val()), msg = $.trim($f.find('[name=message]').val());
    var text = 'Hello ' + $f.attr('data-business') + ', my name is ' + $.trim($f.find('[name=name]').val()) +
      '. I would like to enquire about ' + $f.find('[name=service]').val() + ' in ' + $f.attr('data-city') +
      (area ? ' (' + area + ')' : '') + '.' + (msg ? ' ' + msg : '');
    $note.prop('hidden', true);
    window.open('https://wa.me/' + num + '?text=' + encodeURIComponent(text), '_blank', 'noopener');
  });
});
