"use strict";
// Public Stripe Payment Links only (https://buy.stripe.com/...). Never put a secret key here.
// A blank value hides the pay button for that plan and keeps the email button.
window.CHECKOUT_LINKS = Object.freeze({
  // $100 USD, one 60-minute lesson.
  single: "",
  // $400 USD, the 14-session course. Used only until Jan 1, 2027 12:00 a.m. Pacific.
  courseSale: "",
  // $1,000 USD, the 14-session course. Used from that moment on.
  course: ""
});
