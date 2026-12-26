Element.prototype.scrollTo = () => {}; // jsdom has no layout, so nothing to scroll
// Nor does it open dialogs.
HTMLDialogElement.prototype.showModal = function () { this.open = true; };
HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new Event("close")); };
