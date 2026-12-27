// secp160r1 only, from micro-ecc (BSD licence, see LICENSE.txt). The Bluetooth library carries its own cut-down copy
// of the same code under the same names, so the names here are changed.
#pragma once
#define uECC_VLI_NATIVE_LITTLE_ENDIAN 0
#define uECC_SUPPORTS_secp160r1 1
#define uECC_SUPPORTS_secp192r1 0
#define uECC_SUPPORTS_secp224r1 0
#define uECC_SUPPORTS_secp256r1 0
#define uECC_SUPPORTS_secp256k1 0
#define uECC_SUPPORT_COMPRESSED_POINT 0
#define uECC_set_rng ec160_set_rng
#define uECC_get_rng ec160_get_rng
#define uECC_curve_private_key_size ec160_private_size
#define uECC_curve_public_key_size ec160_public_size
#define uECC_make_key ec160_make_key
#define uECC_shared_secret ec160_shared_secret
#define uECC_valid_public_key ec160_valid_public_key
#define uECC_compute_public_key ec160_compute_public_key
#define uECC_sign ec160_sign
#define uECC_sign_deterministic ec160_sign_deterministic
#define uECC_valid_point ec160_valid_point
#define uECC_verify ec160_verify
#define uECC_secp160r1 ec160_curve
#include "uECC.h"
