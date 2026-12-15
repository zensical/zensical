// Copyright (c) 2025-2026 Zensical and contributors

// SPDX-License-Identifier: MIT
// All contributions are certified under the DCO

// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to
// deal in the Software without restriction, including without limitation the
// rights to use, copy, modify, merge, publish, distribute, sublicense, and/or
// sell copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:

// The above copyright notice and this permission notice shall be included in
// all copies or substantial portions of the Software.

// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NON-INFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
// FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
// IN THE SOFTWARE.

// ----------------------------------------------------------------------------

//! Balanced HTML excerpts with absolute links for standalone feed readers.

use fluent_uri::{Iri, IriRef};
use html5gum::emitters::callback::CallbackEvent;
use html5gum::{DefaultEmitter, Span, Token, Tokenizer};

use crate::compat::mkdocs::html::{Editor, Visitor};

// ----------------------------------------------------------------------------
// Structs
// ----------------------------------------------------------------------------

/// An open element and the output position at which it began.
struct Element {
    name: String,
    start: usize,
}

/// Makes link and image targets independent of the feed's own URL.
struct AbsoluteUrls<'a> {
    base: Iri<&'a str>,
    attribute: bool,
}

// ----------------------------------------------------------------------------
// Implementations
// ----------------------------------------------------------------------------

impl Visitor for AbsoluteUrls<'_> {
    fn visit(
        &mut self, event: &CallbackEvent<'_>, span: Span<usize>,
        editor: &mut Editor<'_>,
    ) {
        match event {
            CallbackEvent::OpenStartTag { .. } => self.attribute = false,
            CallbackEvent::AttributeName { name } => {
                self.attribute = matches!(*name, b"href" | b"src");
            }
            CallbackEvent::AttributeValue { value } if self.attribute => {
                let value = String::from_utf8_lossy(value);
                let Some(target) =
                    IriRef::parse(value.as_ref()).ok().and_then(|reference| {
                        reference.resolve_against(&self.base).ok()
                    })
                else {
                    return;
                };
                let target = target.to_string();
                if target == value {
                    return;
                }
                let escaped = match editor.text(span.start - 1..span.start) {
                    "\"" => {
                        html_escape::encode_double_quoted_attribute(&target)
                            .into_owned()
                    }
                    "'" => html_escape::encode_single_quoted_attribute(&target)
                        .into_owned(),
                    _ => format!(
                        "\"{}\"",
                        html_escape::encode_double_quoted_attribute(&target)
                    ),
                };
                editor.replace(span.start..span.end, escaped);
            }
            _ => {}
        }
    }
}

// ----------------------------------------------------------------------------
// Functions
// ----------------------------------------------------------------------------

/// Selects an explicit excerpt or limits decoded text, preserving HTML nesting.
///
/// A delimiter takes precedence over the character limit. A limit of `-1`
/// retains the full page, including any delimiter. Only paragraphs and their
/// inline formatting may be closed at the cutoff; other partial containers
/// are omitted.
pub fn render(
    content: &str, canonical_url: Option<&str>, delimiter: &str, limit: i64,
) -> String {
    if limit == 0 {
        return String::new();
    }
    let excerpt = (limit != -1 && !delimiter.is_empty())
        .then(|| content.split_once(delimiter))
        .flatten();
    let source = excerpt.map_or(content, |(before, _)| before);

    let mut emitter = DefaultEmitter::<usize>::new_with_span();
    emitter.naively_switch_states(true);
    let tokens = Tokenizer::new_with_emitter(source, emitter)
        .collect::<Result<Vec<_>, _>>()
        .expect("string input is infallible");
    let lengths = text_lengths(&tokens);
    let length = lengths.iter().sum::<usize>();
    let limit = usize::try_from(limit).unwrap_or(usize::MAX);
    let truncated = excerpt.is_none() && length > limit;
    let ellipsis = &"..."[..limit.min(3)];
    let mut remaining = limit.saturating_sub(ellipsis.len());
    let mut output = String::new();
    let mut stack: Vec<Element> = Vec::new();

    for (token, length) in tokens.into_iter().zip(lengths) {
        match token {
            Token::StartTag(tag) => {
                let name = String::from_utf8_lossy(&tag.name).into_owned();
                if !tag.self_closing && !is_void(&name) {
                    stack.push(Element { name, start: output.len() });
                }
                output.push_str(&source[tag.span.start..tag.span.end]);
            }
            Token::EndTag(tag) => {
                if let Some(index) = stack.iter().rposition(|element| {
                    element.name.as_bytes() == tag.name.as_slice()
                }) {
                    stack.truncate(index);
                }
                output.push_str(&source[tag.span.start..tag.span.end]);
            }
            Token::String(text) => {
                let decoded = String::from_utf8_lossy(&text);
                if truncated && length > 0 && length >= remaining {
                    let prefix =
                        decoded.chars().take(remaining).collect::<String>();
                    output.push_str(&html_escape::encode_text(&prefix));
                    output.push_str(ellipsis);
                    break;
                }
                remaining = remaining.saturating_sub(length);
                output.push_str(&source[text.span.start..text.span.end]);
            }
            Token::Comment(comment) => {
                output.push_str(&source[comment.span.start..comment.span.end]);
            }
            Token::Doctype(doctype) => {
                output.push_str(&source[doctype.span.start..doctype.span.end]);
            }
            Token::Error(_) => {}
        }
    }

    let output = finish_excerpt(output, stack);
    if let Some(base) = canonical_url.and_then(|url| Iri::parse(url).ok()) {
        let mut urls = AbsoluteUrls { base, attribute: false };
        if let Some(rewritten) =
            Editor::scan(&output, &mut [&mut urls]).finish()
        {
            return rewritten;
        }
    }
    output
}

/// Counts decoded text outside HTML elements whose contents are not displayed.
fn text_lengths(tokens: &[Token<usize>]) -> Vec<usize> {
    let mut hidden = 0_usize;
    let is_hidden = |name: &[u8]| {
        matches!(name, b"head" | b"script" | b"style" | b"template")
    };
    tokens
        .iter()
        .map(|token| {
            match token {
                Token::StartTag(tag) if is_hidden(&tag.name) => hidden += 1,
                Token::EndTag(tag) if is_hidden(&tag.name) => {
                    hidden = hidden.saturating_sub(1);
                }
                Token::String(text) if hidden == 0 => {
                    return String::from_utf8_lossy(text).chars().count();
                }
                _ => {}
            }
            0
        })
        .collect()
}

/// Closes a partial paragraph and discards other unfinished containers.
fn finish_excerpt(mut output: String, mut stack: Vec<Element>) -> String {
    let keep = if stack.first().is_some_and(|element| element.name == "p") {
        stack
            .iter()
            .skip(1)
            .position(|element| !is_inline(&element.name))
            .map_or(stack.len(), |index| index + 1)
    } else {
        0
    };
    if keep < stack.len() {
        // A partial component must not survive just because its tags can be
        // balanced. Only ordinary paragraph text is safe to shorten.
        output.truncate(stack[keep].start);
        stack.truncate(keep);
    }
    for element in stack.into_iter().rev() {
        output.push_str("</");
        output.push_str(&element.name);
        output.push('>');
    }
    output.trim().to_owned()
}

/// HTML void elements never need a synthetic closing tag.
fn is_void(name: &str) -> bool {
    matches!(
        name,
        "area"
            | "base"
            | "br"
            | "col"
            | "embed"
            | "hr"
            | "img"
            | "input"
            | "link"
            | "meta"
            | "param"
            | "source"
            | "track"
            | "wbr"
    )
}

/// Inline text formatting can be closed along with its enclosing paragraph.
fn is_inline(name: &str) -> bool {
    matches!(
        name,
        "a" | "abbr"
            | "b"
            | "bdi"
            | "bdo"
            | "cite"
            | "code"
            | "data"
            | "del"
            | "dfn"
            | "em"
            | "i"
            | "ins"
            | "kbd"
            | "mark"
            | "q"
            | "rp"
            | "rt"
            | "ruby"
            | "s"
            | "samp"
            | "small"
            | "span"
            | "strong"
            | "sub"
            | "sup"
            | "time"
            | "u"
            | "var"
    )
}

// ----------------------------------------------------------------------------
// Tests
// ----------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::render;

    #[test]
    fn counts_decoded_unicode_without_splitting_entities_or_inline_elements() {
        let content = "<p><strong>é&amp;é&#xE9; &lt;end&gt;</strong></p>";

        let excerpt = render(content, None, "", 8);

        assert_eq!(excerpt, "<p><strong>é&amp;éé ...</strong></p>");
    }

    #[test]
    fn keeps_content_at_the_limit_without_adding_an_ellipsis() {
        let content = "<p><em>é&amp;é</em></p>";

        assert_eq!(render(content, None, "", 3), content);
        assert_eq!(render(content, None, "", 0), "");
        assert_eq!(render(content, None, "", 1), "<p><em>.</em></p>");
    }

    #[test]
    fn explicit_delimiters_override_the_limit_but_full_content_ignores_them() {
        let content =
            "<p>Complete paragraph.</p><!-- more --><p>Remainder.</p>";

        assert_eq!(
            render(content, None, "<!-- more -->", 5),
            "<p>Complete paragraph.</p>"
        );
        assert_eq!(render(content, None, "<!-- more -->", -1), content);
    }

    #[test]
    fn drops_the_outermost_partial_container() {
        let content = concat!(
            "<p>Intro.</p>\n<div><p>Title</p><div><p>Partial ",
            "<!-- more -->remainder.</p></div></div>"
        );

        let excerpt = render(content, None, "<!-- more -->", 160);

        assert_eq!(excerpt, "<p>Intro.</p>");
    }

    #[test]
    fn closes_paragraphs_at_the_separator_without_an_ellipsis() {
        let content = "<p>Intro <em>kept<!-- more --> remainder</em></p>";

        let excerpt = render(content, None, "<!-- more -->", 160);

        assert_eq!(excerpt, "<p>Intro <em>kept</em></p>");
    }

    #[test]
    fn drops_other_partial_containers_at_either_cutoff() {
        // Unknown components and headings follow the same rule as admonitions.
        for tag in ["h2", "div", "pre", "table", "custom-element", "span"] {
            let content = format!(
                "<p>Intro.</p><{tag}>Long<!-- more --> remainder</{tag}>"
            );

            let delimited = render(&content, None, "<!-- more -->", 160);
            let limited = render(&content, None, "", 12);

            assert_eq!(delimited, "<p>Intro.</p>", "separator inside {tag}");
            assert_eq!(limited, "<p>Intro.</p>", "text limit inside {tag}");
        }
    }

    #[test]
    fn drops_partial_components_inside_a_paragraph() {
        let content =
            "<p>Intro <custom-element>Long remainder</custom-element></p>";

        let excerpt = render(content, None, "", 12);

        assert_eq!(excerpt, "<p>Intro </p>");
    }

    #[test]
    fn hidden_text_does_not_consume_the_character_limit() {
        let content = concat!(
            "<style>p { color: red; }</style>",
            "<script>console.log('not visible');</script>",
            "<template>Hidden content.</template>",
            "<p><em>Visible text</em></p>"
        );

        let excerpt = render(content, None, "", 10);

        assert!(excerpt.ends_with("<p><em>Visible...</em></p>"));
    }

    #[test]
    fn resolves_urls_from_the_page_and_retains_attribute_quoting() {
        let content = concat!(
            "<p><a href='../other/?a=1&amp;b=2'>Other</a>",
            "<a href=\"#here\">Here</a><a href=?q=1>Query</a>",
            "<img src='/image.svg' alt='Image'>",
            "<a href='mailto:me@example.org'>Mail</a></p>"
        );

        let excerpt =
            render(content, Some("https://example.org/docs/post/"), "", -1);

        assert_eq!(excerpt, concat!(
            "<p><a href='https://example.org/docs/other/?a=1&amp;b=2'>Other</a>",
            "<a href=\"https://example.org/docs/post/#here\">Here</a>",
            "<a href=\"https://example.org/docs/post/?q=1\">Query</a>",
            "<img src='https://example.org/image.svg' alt='Image'>",
            "<a href='mailto:me@example.org'>Mail</a></p>"
        ));
    }

    #[test]
    fn closes_inline_elements_without_closing_void_elements() {
        let content = "<p><img src='image.svg'><br><em>Long text</em></p>";

        let excerpt = render(content, None, "", 7);

        assert_eq!(excerpt, "<p><img src='image.svg'><br><em>Long...</em></p>");
    }
}
