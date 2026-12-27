# Promotions roadmap

Plan for the promotion features of the shared storefront backend. Written in
issue #957. Phase 1 (sales campaigns) is implemented (issue #959); its rules
are in [business-rules.md](business-rules.md#sales-campaigns). Phases 2 to 4
below are **plans only**: each needs its own issue, its own questions
answered, and its own business-rules entry before any code.

## Principles

- **Price first.** The product price is worked out by one rule
  (`product_api/services/pricing.py`): live campaign price, then the product's
  own discount, then the regular price. Later phases add to the cart or
  checkout; they do not add a second way to price a product.
- **Computed, not scheduled.** Start and end are checked against the clock on
  every request. No background job flips a price or a banner.
- **Configuration, never store-specific code.** No promotion logic names a
  storefront.
- **Orders keep what the customer paid.** Every promotion records what it did
  on the order line or order, as a copy, so later edits never rewrite history.
- **Permissions per action.** View/add/change/delete plus dedicated
  permissions for publishing and cancelling, as for blog posts and campaigns.

## Phase 1 - Sales campaigns (implemented)

One discount rule over many products, with banners, a landing page, a countdown
and storefront links. See the business rules. Reserves one thing for later
phases: a promotion rule below may carry an optional link to a campaign, so it
is live only while that campaign is `LIVE`.

## Phase 2 - Free shipping rules (plan)

Extends the existing per-rate `free_shipping_threshold`
(`shipping_api.ShippingRate`) with rules that live outside a rate.

- **What:** a rule that makes shipping free when conditions hold: a minimum
  order amount (after campaign and product discounts), optional shipping
  zones or methods, an optional date window, optionally tied to a campaign.
- **Where it plugs in:** the shipping charge calculation used by checkout
  validation and order creation; the cart shows the saving.
- **Data sketch:** `FreeShippingRule` (name, minimum amount, zones, window,
  optional campaign, state), copied onto the order as the shipping charge
  waived and the rule name.
- **To decide before building:** whether several rules combine (best one wins
  is the proposal), whether it can stack with a coupon, and whether the
  existing per-rate threshold stays as it is (proposal: yes, the better of the
  two applies).

## Phase 3 - Coupons (plan)

A code the customer enters at checkout.

- **What:** flat or percentage order discount (and optionally free shipping),
  with a minimum order amount, an optional maximum discount, a validity window,
  a total usage limit and a per-customer limit, optionally limited to
  products, categories or brands, optionally tied to a campaign.
- **Where it plugs in:** checkout validation and order creation (apply, show,
  re-check at confirm), using the order-level `Sale.discount_amount` that is
  already reserved for order discounts.
- **Data sketch:** `Coupon` (code unique case-insensitively, rule, limits,
  window, state), `CouponRedemption` (coupon, sale, customer, amount) as the
  usage ledger; the order keeps the code and the amount.
- **To decide before building:** whether a coupon applies to products already
  on a campaign or own discount (proposal: configurable per coupon, default off),
  stacking of several coupons (proposal: one per order), guest use (proposal:
  signed-in customers only at first), how a cancelled or returned order frees a
  redemption, and accounting treatment of the discount.

## Phase 4 - Buy X get Y (plan)

The most complex phase; it changes what an order contains.

- **What:** buy a quantity of X products and get Y free or at a discount
  (for example buy 2 get 1 free, or buy a laptop and get a mouse at 50%),
  within a date window, optionally tied to a campaign.
- **Where it plugs in:** cart (shows the free or discounted lines), checkout
  validation and order creation, stock reservation, invoice.
- **Data sketch:** `BuyXGetYRule` (trigger products or categories and quantity,
  reward products and quantity, reward discount percent where 100 is free,
  window, optional campaign, state); order lines created for the reward carry
  a marker and the rule name; stock is deducted for them like any line.
- **To decide before building:** whether the reward is added automatically or
  chosen by the customer, what happens when the reward is out of stock, how
  returns of the trigger or the reward are handled, whether the rule repeats
  (buy 4 get 2), and how it interacts with campaigns and coupons.

## Order of work

1. Phase 1 (campaigns): backend, then frontend, then a dev end-to-end test.
2. Phase 2 (free shipping): smallest, reuses shipping and campaign links.
3. Phase 3 (coupons): touches checkout and the order ledger.
4. Phase 4 (buy X get Y): after the first three are stable.

Each later phase starts with its own question round, a docs-only PR, then the
backend and the frontend, following the repository's task workflow.
