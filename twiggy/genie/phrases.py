"""What the host itself says, in English and Hinglish. The model writes everything else."""

_PHRASES = {
    "ask": ("Shall I place this order? (yes / no)", "Order kar doon? (haan / nahi)"),
    "total": ("Total ₹{total}, about {eta} min, to {address}.", "Total ₹{total}, lagbhag {eta} min, {address} par."),
    "over_budget": ("Heads-up: this is over your usual ₹{budget} budget.", "Dhyan dein: yeh aapke usual ₹{budget} budget se zyada hai."),
    "big": ("It is above ₹{limit}, so I'll check with you twice.", "Yeh ₹{limit} se upar hai, isliye main do baar poochhunga."),
    "unlabelled": ("Our menus don't label {what}, so I can't check for it. Please ask the restaurant.",
                   "Hamare menu mein {what} ki jaankari nahi hoti, isliye main check nahi kar sakta. Restaurant se zaroor poochh lein."),
    "unlabelled_stop": ("Our menus don't label {what}, so I can't promise any dish is free of it, and I haven't added anything.{known} "
                        "If you still want to order, tell me the dish and check with the restaurant.",
                        "Hamare menu mein {what} ki jaankari nahi hoti, isliye main kisi dish ki guarantee nahi de sakta. Maine kuch add nahi kiya.{known} "
                        "Phir bhi order karna ho to dish batayein aur restaurant se poochh lein."),
    "unlabelled_known": (" I will keep avoiding {what}.", " {what} se main bachta rahunga."),
    "placed": ("Order placed with {restaurant}! ₹{total}, about {eta} min. I'll post updates here. You can cancel until the kitchen starts.",
               "{restaurant} mein order ho gaya! ₹{total}, lagbhag {eta} min. Updates yahin milenge. Kitchen shuru hone tak cancel kar sakte hain."),
    "second": ("Just to be sure, because it's a big one: ₹{total} in total. Place it? (yes / no)",
               "Bada order hai, isliye ek baar aur: total ₹{total}. Pakka order kar doon? (haan / nahi)"),
    "declined": ("Okay, not ordering. Your cart is still here if you want to change something.",
                 "Theek hai, order nahi kar raha. Cart yahin hai, kuch badalna ho to batayein."),
    "stale": ("That preview is out of date, so I haven't ordered anything. Here is the current one.",
              "Cart badal gaya hai, isliye maine order nahi kiya. Yeh raha naya preview."),
    "over_limit": ("Shall I go over that limit this time? I'll show you the order before placing it.",
                   "Is baar limit se upar chalein? Order karne se pehle main dikha dunga."),
    "pick": ("Which one would you like?", "Inmein se kaunsa chahiye?"),
    "not_added": ("Sorry, I haven't added anything yet. Which dish would you like?",
                  "Sorry, abhi kuch add nahi hua hai. Kaunsi dish chahiye?"),
    "instead": ("You could have {what}. Which one would you like?", "Yeh mil sakta hai: {what}. Inmein se kaunsa chahiye?"),
    "change": ("What would you like to change?", "Kya badalna chahenge?"),
    "cleared": ("Your cart is empty. What would you like?", "Cart khaali hai. Kya khayenge?"),
    "address": ("I can't change your address from chat, so nobody can redirect your food. Open Profile to update it.",
                "Address chat se nahi badal sakta, taaki koi aapka khana kahin aur na bhej de. Profile kholkar badlein."),
    "keep": ("Okay, I haven't cancelled anything.", "Theek hai, kuch cancel nahi kiya."),
    "policy": ("You can cancel until the kitchen starts cooking. Say 'cancel my order' and I'll do it.",
               "Kitchen mein khana banna shuru hone tak cancel kar sakte hain. 'Cancel my order' bol dein."),
    "cancel_unclear": ("Do you want to empty your cart, or cancel the order you already placed?",
                       "Cart khaali karun, ya jo order ho chuka hai use cancel karun?"),
    "group": ("Share this link with your friends: {url}\nThey can add dishes from {restaurant} for the next {hours} hours. "
              "Everything lands in your cart, and only you can place the order.",
              "Yeh link doston ko bhejein: {url}\nWoh agle {hours} ghante {restaurant} se dishes add kar sakte hain. "
              "Sab aapke cart mein aayega, aur order sirf aap kar sakte hain."),
}


def say(key: str, hinglish: bool, **values) -> str:
    return _PHRASES[key][hinglish].format(**values)
