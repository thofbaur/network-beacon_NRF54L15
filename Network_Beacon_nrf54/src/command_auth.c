#include <errno.h>
#include <string.h>

#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>

#include "command_auth.h"

/* SHA-256 (FIPS 180-4), small and portable: one block at a time. */

struct sha256_ctx {
	uint32_t state[8];
	uint64_t total;
	uint8_t block[64];
	size_t used;
};

static const uint32_t sha256_k[64] = {
	0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
	0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
	0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
	0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
	0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
	0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
	0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
	0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
	0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
	0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
	0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
};

static uint32_t ror(uint32_t x, unsigned int n)
{
	return (x >> n) | (x << (32U - n));
}

static void sha256_block(struct sha256_ctx *ctx, const uint8_t *p)
{
	uint32_t w[64];
	uint32_t a, b, c, d, e, f, g, h;

	for (int i = 0; i < 16; i++) {
		w[i] = ((uint32_t)p[4 * i] << 24) | ((uint32_t)p[4 * i + 1] << 16) |
		       ((uint32_t)p[4 * i + 2] << 8) | (uint32_t)p[4 * i + 3];
	}
	for (int i = 16; i < 64; i++) {
		uint32_t s0 = ror(w[i - 15], 7) ^ ror(w[i - 15], 18) ^ (w[i - 15] >> 3);
		uint32_t s1 = ror(w[i - 2], 17) ^ ror(w[i - 2], 19) ^ (w[i - 2] >> 10);

		w[i] = w[i - 16] + s0 + w[i - 7] + s1;
	}

	a = ctx->state[0]; b = ctx->state[1]; c = ctx->state[2]; d = ctx->state[3];
	e = ctx->state[4]; f = ctx->state[5]; g = ctx->state[6]; h = ctx->state[7];
	for (int i = 0; i < 64; i++) {
		uint32_t s1 = ror(e, 6) ^ ror(e, 11) ^ ror(e, 25);
		uint32_t ch = (e & f) ^ (~e & g);
		uint32_t t1 = h + s1 + ch + sha256_k[i] + w[i];
		uint32_t s0 = ror(a, 2) ^ ror(a, 13) ^ ror(a, 22);
		uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
		uint32_t t2 = s0 + maj;

		h = g; g = f; f = e; e = d + t1;
		d = c; c = b; b = a; a = t1 + t2;
	}
	ctx->state[0] += a; ctx->state[1] += b; ctx->state[2] += c; ctx->state[3] += d;
	ctx->state[4] += e; ctx->state[5] += f; ctx->state[6] += g; ctx->state[7] += h;
}

static void sha256_init(struct sha256_ctx *ctx)
{
	static const uint32_t iv[8] = {
		0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
		0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
	};

	memcpy(ctx->state, iv, sizeof(iv));
	ctx->total = 0;
	ctx->used = 0;
}

static void sha256_update(struct sha256_ctx *ctx, const uint8_t *data, size_t len)
{
	ctx->total += len;
	while (len > 0) {
		size_t n = MIN(len, sizeof(ctx->block) - ctx->used);

		memcpy(&ctx->block[ctx->used], data, n);
		ctx->used += n;
		data += n;
		len -= n;
		if (ctx->used == sizeof(ctx->block)) {
			sha256_block(ctx, ctx->block);
			ctx->used = 0;
		}
	}
}

static void sha256_final(struct sha256_ctx *ctx, uint8_t out[COMMAND_AUTH_SHA256_LEN])
{
	uint64_t bits = ctx->total * 8U;
	uint8_t pad = 0x80;
	uint8_t zero = 0;
	uint8_t length[8];

	sha256_update(ctx, &pad, 1);
	while (ctx->used != 56) {
		sha256_update(ctx, &zero, 1);
	}
	for (int i = 0; i < 8; i++) {
		length[i] = (uint8_t)(bits >> (56 - 8 * i));
	}
	sha256_update(ctx, length, sizeof(length));
	for (int i = 0; i < 8; i++) {
		out[4 * i] = (uint8_t)(ctx->state[i] >> 24);
		out[4 * i + 1] = (uint8_t)(ctx->state[i] >> 16);
		out[4 * i + 2] = (uint8_t)(ctx->state[i] >> 8);
		out[4 * i + 3] = (uint8_t)ctx->state[i];
	}
}

void command_auth_sha256(const uint8_t *data, size_t len,
			 uint8_t out[COMMAND_AUTH_SHA256_LEN])
{
	struct sha256_ctx ctx;

	sha256_init(&ctx);
	sha256_update(&ctx, data, len);
	sha256_final(&ctx, out);
}

/* RFC 2104 with a key of at most one block (the fleet key is 16 bytes). */
void command_auth_hmac_sha256(const uint8_t *key, size_t key_len,
			      const uint8_t *msg, size_t len,
			      uint8_t out[COMMAND_AUTH_SHA256_LEN])
{
	uint8_t pad[64];
	uint8_t inner[COMMAND_AUTH_SHA256_LEN];
	struct sha256_ctx ctx;

	if (key_len > sizeof(pad)) {
		key_len = sizeof(pad);
	}

	memset(pad, 0x36, sizeof(pad));
	for (size_t i = 0; i < key_len; i++) {
		pad[i] ^= key[i];
	}
	sha256_init(&ctx);
	sha256_update(&ctx, pad, sizeof(pad));
	sha256_update(&ctx, msg, len);
	sha256_final(&ctx, inner);

	memset(pad, 0x5c, sizeof(pad));
	for (size_t i = 0; i < key_len; i++) {
		pad[i] ^= key[i];
	}
	sha256_init(&ctx);
	sha256_update(&ctx, pad, sizeof(pad));
	sha256_update(&ctx, inner, sizeof(inner));
	sha256_final(&ctx, out);
}

static uint8_t fleet_key[COMMAND_AUTH_KEY_LEN];
static uint8_t fingerprint[COMMAND_AUTH_FINGERPRINT_LEN];
static bool key_valid;

static int hex_value(char c)
{
	if (c >= '0' && c <= '9') {
		return c - '0';
	}
	if (c >= 'a' && c <= 'f') {
		return c - 'a' + 10;
	}
	if (c >= 'A' && c <= 'F') {
		return c - 'A' + 10;
	}
	return -1;
}

int command_auth_init(void)
{
	const char *hex = CONFIG_DSA_FLEET_KEY;
	uint8_t digest[COMMAND_AUTH_SHA256_LEN];

	key_valid = false;
	if (strlen(hex) != 2U * COMMAND_AUTH_KEY_LEN) {
		printk("Fleet key missing or not 32 hex digits: parameter sets rejected\n");
		return -EINVAL;
	}
	for (size_t i = 0; i < COMMAND_AUTH_KEY_LEN; i++) {
		int hi = hex_value(hex[2 * i]);
		int lo = hex_value(hex[2 * i + 1]);

		if (hi < 0 || lo < 0) {
			printk("Fleet key is not hex: parameter sets rejected\n");
			return -EINVAL;
		}
		fleet_key[i] = (uint8_t)((hi << 4) | lo);
	}

	command_auth_sha256(fleet_key, sizeof(fleet_key), digest);
	memcpy(fingerprint, digest, sizeof(fingerprint));
	key_valid = true;
	printk("Fleet key fingerprint %02x%02x%02x%02x\n", fingerprint[0],
	       fingerprint[1], fingerprint[2], fingerprint[3]);
	return 0;
}

const uint8_t *command_auth_fingerprint(void)
{
	return fingerprint;
}

bool command_auth_check(const uint8_t *msg, size_t len, const uint8_t *mac,
			size_t mac_len)
{
	uint8_t expected[COMMAND_AUTH_SHA256_LEN];
	uint8_t diff = 0;

	if (!key_valid || mac_len == 0 || mac_len > sizeof(expected)) {
		return false;
	}

	command_auth_hmac_sha256(fleet_key, sizeof(fleet_key), msg, len, expected);
	for (size_t i = 0; i < mac_len; i++) {
		diff |= (uint8_t)(expected[i] ^ mac[i]);
	}
	return diff == 0;
}
