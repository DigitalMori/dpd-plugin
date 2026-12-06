# DPD

Create DPD labels for orders from ZenShop, keep the tracking number on the order and sync delivery status. The core is untouched.

## Which DPD API, and why
The plugin uses **DPD Shipper Web Services** (the DPD Group's DELIS-based services at `public-ws.dpd.com`; test servers at `public-ws-stage.dpd.com`): `LoginService` V2.0, `ShipmentService` V4.4, `ParcelLifeCycleService` V2.0 and `ParcelShopFinderService` V5.0. It is the documented, contract-based DPD integration available to merchants with a DELIS account across the DPD Group's EU network, with a stage environment and labels returned as PDF in the same call. It is **SOAP/XML** (not REST), so the plugin builds the small XML requests by hand with the standard library and no extra dependency. Country-specific REST APIs (e.g. DPD UK) were not chosen because they do not serve EU merchants in general.

## Setup
1. Get a DELIS ID and password for the Shipper Web Services from your DPD contact. Enter them in the plugin settings (the password is stored encrypted).
2. Keep **DPD test mode** on while trying (test labels are not valid), then turn it off.
3. Enter the product code (default `CL`, Classic) and the sender address printed on labels. The sending depot is read from the login answer.

## API (permission `orders:manage`, under `/api/v1/plugins/dpd`)
- `POST /orders/{id}/parcel` creates the shipment and label (idempotent) and moves the order to *shipped*.
- `GET /orders/{id}/parcel` tracking number and URL, status. `GET /orders/{id}/label` the label PDF (stored in the `dpd_shipments` table, as DPD returns it inline).
- `DELETE /orders/{id}/parcel` forgets the shipment locally so another label can be made. DPD's Shipper Web Services expose no cancel call here; a label never handed to DPD is simply not invoiced. Confirm this with your DPD contact.
- `POST /orders/{id}/tracking/refresh` polls DPD for the parcel's latest status. DPD offers no push webhook, so there is none; a *Delivered* status completes a shipped order. The order panel has a *Refresh status* button.
- The "order shipped" email and the order detail show the tracking code (the plugin answers `get_shipment_tracking`).
- Pickup points: the plugin answers `get_pickup_points` with DPD Pickup parcel shops near the postal code (provider `dpd`); a chosen shop is sent as `parcelShopDelivery` when the label is created.

## Limits
- Rates at checkout are **not** in v1.0.0 (the store's weight tiers apply). Return labels are **not** in v1.0.0.
- One parcel per order; no customs data (non-EU destinations), no cash on delivery, no extra services (Predict, saturday delivery...).
- Delivery status is pulled on demand, not in the background.

## Unverified against live API
The client was tested only with mocked transports. Request and response shapes (service versions and paths, element names such as `storeOrders`/`parcellabelsPDF`/`parcelLabelNumber`, `getTrackingData` status codes such as `DELIVERED`, the `findParcelShops` parameters, the tracking URL, label paper format A6) are written from the DPD documentation as remembered, not checked against a live account. With real credentials confirm: the login and the stage/production URLs; that the `storeOrders` request is accepted as built (element order matters in SOAP), including the product code and parcel-shop delivery; the label PDF; the tracking status values and the `isCurrentStatus` flag; that `findParcelShops` accepts country plus postal code only (it may need coordinates or a city) and the unit of `distance`; and whether your DPD country has a cancel option.

## Tests
`python -m pytest -q -p tests.conftest ../plugin/tests` from the ZenShop dir, with the plugin copied to `app/plugins/dpd`.
