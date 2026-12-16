// PUBLIC demo key used only by the host tests and the hardware-free demo.
// It is in the repository on purpose. Never flash a board with it.
// Hex: 7061726b6966792d64656d6f2d6b65792d6e6f742d7365637265742d21212121  ("parkify-demo-key-not-secret-!!!!")
#pragma once
static const uint8_t PARKIFY_KEY[32] = {'p', 'a', 'r', 'k', 'i', 'f', 'y', '-', 'd', 'e', 'm',
                                        'o', '-', 'k', 'e', 'y', '-', 'n', 'o', 't', '-', 's',
                                        'e', 'c', 'r', 'e', 't', '-', '!', '!', '!', '!'};
