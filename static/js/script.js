// script.js - small JavaScript used on all pages

// 1. Open/close the menu on mobile screens
var navToggle = document.getElementById("navToggle");
var navLinks = document.getElementById("navLinks");

if (navToggle) {
    navToggle.addEventListener("click", function () {
        navLinks.classList.toggle("open");
    });
}

// 2. Close a success/error message when the x button is clicked
var closeButtons = document.querySelectorAll(".flash-close");
closeButtons.forEach(function (button) {
    button.addEventListener("click", function () {
        button.parentElement.style.display = "none";
    });
});

// 3. Animate the impact numbers (counts up from 0 to the real number from the database)
var counters = document.querySelectorAll(".counter");

counters.forEach(function (counter) {
    var target = parseInt(counter.getAttribute("data-target"));
    if (isNaN(target) || target === 0) {
        return;
    }

    var current = 0;
    var step = Math.max(1, Math.ceil(target / 60));

    var timer = setInterval(function () {
        current = current + step;
        if (current >= target) {
            current = target;
            clearInterval(timer);
        }
        counter.textContent = current;
    }, 25);
});

// 4. Check the registration form in the browser before it is sent to the server
//    (the server checks everything again, so this is only for user comfort)
var registerForm = document.getElementById("registerForm");

if (registerForm) {
    registerForm.addEventListener("submit", function (event) {
        var password = document.getElementById("password").value;
        var confirmPassword = document.getElementById("confirm_password").value;
        var phone = document.getElementById("phone").value.trim();
        var errorBox = document.getElementById("formError");
        var message = "";

        if (password.length < 6) {
            message = "Password must be at least 6 characters long.";
        } else if (password !== confirmPassword) {
            message = "Password and Confirm Password do not match.";
        } else if (phone !== "" && !/^[0-9]{10}$/.test(phone)) {
            message = "Phone number must have exactly 10 digits.";
        }

        if (message !== "") {
            event.preventDefault();      // stop the form from being sent
            errorBox.textContent = message;
        }
    });
}

// 5. Ask "Are you sure?" before a form that has a data-confirm message is sent
//    Used for Withdraw (now) and Delete buttons (later steps)
var confirmForms = document.querySelectorAll("form[data-confirm]");
confirmForms.forEach(function (form) {
    form.addEventListener("submit", function (event) {
        if (!confirm(form.getAttribute("data-confirm"))) {
            event.preventDefault();      // user clicked Cancel
        }
    });
});

// 6. Entry / Exit desk
//    After each scan the page reloads, so keep the cursor in the Volunteer ID box
//    and select what is already there, so the admin can type the next ID straight away.
var volunteerCodeBox = document.getElementById("volunteerCode");
if (volunteerCodeBox) {
    volunteerCodeBox.focus();
    volunteerCodeBox.select();
}

/* ---------- Donate page: the quick-amount buttons fill the amount box ---------- */
var amountBox = document.getElementById("amount");
document.querySelectorAll(".amount-chip").forEach(function (chip) {
    chip.addEventListener("click", function () {
        if (amountBox) {
            amountBox.value = chip.getAttribute("data-amount");
            amountBox.focus();
        }
    });
});

/* ---------- Change password page: quick check before the form is sent ---------- */
var passwordForm = document.getElementById("passwordForm");
if (passwordForm) {
    passwordForm.addEventListener("submit", function (event) {
        var message = "";
        var newPassword = document.getElementById("new_password").value;
        if (newPassword.length < 6) {
            message = "New password must be at least 6 characters long.";
        } else if (newPassword !== document.getElementById("confirm_password").value) {
            message = "New password and confirm password do not match.";
        }
        document.getElementById("passwordError").textContent = message;
        if (message !== "") {
            event.preventDefault();
        }
    });
}

/* ---------- Reset password page: quick check before the form is sent ---------- */
var resetForm = document.getElementById("resetForm");
if (resetForm) {
    resetForm.addEventListener("submit", function (event) {
        var message = "";
        var newPassword = document.getElementById("new_password").value;
        if (newPassword.length < 6) {
            message = "New password must be at least 6 characters long.";
        } else if (newPassword !== document.getElementById("confirm_password").value) {
            message = "New password and confirm password do not match.";
        }
        document.getElementById("resetError").textContent = message;
        if (message !== "") {
            event.preventDefault();
        }
    });
}
